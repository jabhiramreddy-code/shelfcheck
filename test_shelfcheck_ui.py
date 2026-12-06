import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from shelfcheck_ui import create_server


@pytest.fixture
def app(tmp_path):
    with create_server(tmp_path, port=0) as server:
        host, port = server.server_address
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield f"http://{host}:{port}"
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(app, path, payload=None):
    if payload is None:
        return urlopen(app + path, timeout=10)
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    return urlopen(Request(app + path, data=body, headers=headers), timeout=10)


def read_json(app, path, payload=None):
    with request(app, path, payload) as response:
        assert response.headers.get_content_type() == "application/json"
        return json.load(response)


def get_example(app, skill):
    examples = read_json(app, "/api/examples")["examples"]
    example = next(example for example in examples if example["skill"] == skill)
    return read_json(app, "/api/pair", {"source": "example", "example_id": example["id"]})


def test_server_serves_the_browser_entry_point_and_assets(app):
    with request(app, "/") as response:
        assert response.headers.get_content_type() == "text/html"
        page = response.read().decode()
    assert 'src="/app.js"' in page and 'href="/styles.css"' in page
    for path, content_type in (("/app.js", "text/javascript"), ("/styles.css", "text/css")):
        with request(app, path) as response:
            assert response.headers.get_content_type() == content_type
            assert response.read()


def test_examples_serve_a_pair_and_demo_grades_both_answers(app):
    examples = read_json(app, "/api/examples")["examples"]
    assert {example["skill"] for example in examples} == {"position", "adjacency", "count"}
    assert len({example["id"] for example in examples}) == len(examples)

    pair = get_example(app, "position")
    assert pair["skill"] == "position"
    assert pair["question"]
    first, second = pair["cases"]
    assert {first["reference"], second["reference"]} == {"YES", "NO"}
    images = []
    for case in (first, second):
        with request(app, case["image_url"]) as response:
            assert response.headers.get_content_type() == "image/png"
            images.append(response.read())
    assert all(image.startswith(b"\x89PNG\r\n\x1a\n") for image in images)
    assert images[0] != images[1]

    result = read_json(app, "/api/evaluate", {"pair_id": pair["id"], "provider": "demo"})
    assert result["provider"] == "demo"
    assert [case["id"] for case in result["cases"]] == [first["id"], second["id"]]
    assert [case["response"] for case in result["cases"]] == [first["reference"]] * 2
    assert [case["status"] for case in result["cases"]] == ["correct", "wrong"]
    assert result["metrics"]["correct"] == 1
    assert result["metrics"]["paired_correct"] == 0
    assert result["metrics"]["coverage"] == 1
    assert result.get("question_only") is None


@pytest.mark.parametrize("skill, allowed", [
    ("position", {"YES", "NO"}),
    ("adjacency", {"YES", "NO"}),
    ("count", {"TOP", "BOTTOM"}),
])
def test_generate_returns_requested_skill_with_a_repeatable_pair(app, skill, allowed):
    form = {"source": "generated", "seed": 70, "skill": skill}
    first = read_json(app, "/api/pair", form)
    second = read_json(app, "/api/pair", form)
    assert first["skill"] == second["skill"] == skill
    assert first["seed"] == second["seed"] == 70
    assert first["question"] == second["question"]
    assert {case["reference"] for case in first["cases"]} == allowed
    assert [(case["id"], case["reference"]) for case in first["cases"]] == [
        (case["id"], case["reference"]) for case in second["cases"]
    ]


def test_ollama_uses_only_the_selected_pair_and_reports_question_coverage(app, monkeypatch):
    pair = get_example(app, "count")
    answers_by_image = {}
    for case in pair["cases"]:
        with request(app, case["image_url"]) as response:
            answers_by_image[response.read()] = case["reference"]
    calls = []

    def fake_call(provider, model, question, image, secret, **options):
        assert provider == "ollama" and model == "test-vision"
        assert question == pair["question"] and secret is None
        assert options["ollama_max_tokens"] == 512
        calls.append(image)
        return {"output": answers_by_image[image] if image is not None else "", "raw": {}}

    monkeypatch.setattr("evaluation.check_ollama_model", lambda model: {"modified_at": "test"})
    monkeypatch.setattr("evaluation.call_model", fake_call)
    result = read_json(app, "/api/evaluate", {
        "pair_id": pair["id"], "provider": "ollama", "model": "test-vision",
    })

    assert result["provider"] == "ollama"
    assert result["model"] == "test-vision"
    assert len(calls) == 4 and calls.count(None) == 2
    assert {image for image in calls if image is not None} == set(answers_by_image)
    assert [case["status"] for case in result["cases"]] == ["correct", "correct"]
    assert result["metrics"]["paired_correct"] == 1
    assert result["question_only"]["coverage"] == 0


@pytest.mark.parametrize("path, payload, status", [
    ("/api/pair", {"source": "generated", "seed": 42, "skill": "unknown"}, 400),
    ("/api/evaluate", {"pair_id": "missing", "provider": "demo"}, 404),
])
def test_api_returns_structured_errors(app, path, payload, status):
    with pytest.raises(HTTPError) as info:
        request(app, path, payload)
    with info.value as response:
        assert response.code == status
        assert response.headers.get_content_type() == "application/json"
        assert json.load(response)["error"]
