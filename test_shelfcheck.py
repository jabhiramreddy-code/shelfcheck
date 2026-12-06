import json
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from evaluation import baseline, evaluate, grade, lock, score
from shelfcheck import SKILLS, answer, generate, make_pair, question, swapped, validate, write_json


@pytest.mark.parametrize("skill", SKILLS)
def test_question_and_edit(skill):
    for seed in range(75):
        rule, edit, (first, second) = make_pair(seed, skill)
        assert swapped(first, edit) == second
        assert sum(a != b for r,s in zip(first, second) for a,b in zip(r,s)) == 2
        allowed = {"TOP", "BOTTOM"} if skill == "count" else {"YES", "NO"}
        assert {answer(first, rule), answer(second, rule)} == allowed
        assert rule["target"] in question(rule)
        assert all(token in question(rule) for token in allowed)


def test_known_answers():
    scene = [["VELTO", "NORVI", "VELTO"], ["NORVI", "UMBERA", "VELTO"]]
    rule = dict(skill="count", target="VELTO")
    assert answer(scene, rule) == "TOP"
    for skill in ("position", "adjacency"):
        rule = dict(skill=skill, target="VELTO", other="NORVI", row=1)
        assert answer(scene, rule) == "NO"
        assert answer([scene[0], ["VELTO", "NORVI", "UMBERA"]], rule) == "YES"
    with pytest.raises(ValueError, match="tie"):
        answer([scene[1], scene[1]], dict(skill="count", target="VELTO"))


def test_determinism(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        generate(root, 1000, 3)
        validate(root)
    assert (a / "manifest.json").read_bytes() == (b / "manifest.json").read_bytes()
    assert all(path.read_bytes() == (b / "images" / path.name).read_bytes()
               for path in (a / "images").iterdir())


def test_generation_preserves_an_existing_unlocked_dataset(tmp_path):
    generate(tmp_path, 1000, 1)
    original = (tmp_path / "manifest.json").read_bytes()
    with pytest.raises(ValueError, match="fresh output directory"):
        generate(tmp_path, 1001, 3)
    assert (tmp_path / "manifest.json").read_bytes() == original
    assert validate(tmp_path)["seed"] == 1000
    assert len(list((tmp_path / "images").iterdir())) == 2


@pytest.mark.parametrize("damage", ["answer", "question", "scene", "edit", "image", "identity"])
def test_broken_samples(tmp_path, damage):
    generate(tmp_path, 20000, 1)
    manifest = validate(tmp_path)
    pair = manifest["pairs"][0]
    a, b = pair["cases"]
    if damage == "image":
        (tmp_path / a["image"]).write_bytes(b"bad PNG")
    elif damage == "answer":
        a["accepted"] = b["accepted"]
    elif damage == "question":
        a["question"] += " changed"
    elif damage == "scene":
        a["scene"][0][0] = "UNKNOWN"
    elif damage == "identity":
        b["id"] = a["id"]
    else:
        pair["edit"] = [[0, 0], [0, 1]]
    write_json(tmp_path / "manifest.json", manifest)
    with pytest.raises(ValueError):
        validate(tmp_path)


def test_scores(tmp_path):
    generate(tmp_path, 1000, 3)
    pairs = validate(tmp_path)["pairs"]
    results = {f"image/{case['id']}": {"output": f" {case['accepted'][0].lower()} "}
               for pair in pairs for case in pair["cases"]}
    assert score(pairs, results, "image")["all"]["paired_accuracy"] == 1
    assert baseline(pairs)["all"]["per_image_accuracy"] == 0.5
    assert baseline(pairs)["all"]["paired_accuracy"] == 0
    first, second = pairs[0]["cases"]
    results[f"image/{first['id']}"] = {"output": "YES."}
    results[f"image/{second['id']}"] = {"error": "HTTP 429"}
    assert grade(first, "position", None) == "missing"
    position = score(pairs, results, "image")["position"]
    assert position["invalid"] == position["api_failure"] == 1
    assert position["coverage"] == position["paired_accuracy"] == 0


def test_budget_resume_and_lock(tmp_path):
    root, out = tmp_path / "data", tmp_path / "run"
    generate(root, 1000, 3)
    write_json(root / "lock.json", lock(root))
    args = SimpleNamespace(dataset=root, out=out, provider="fixture", model=None, shuffle_seed=42,
                           limit_pairs=None, request_budget=4, retries=0)
    evaluate(args)
    first = json.loads((out / "run.json").read_bytes())
    assert len(first["attempts"]) == 4
    args.request_budget = 12
    evaluate(args)
    second = json.loads((out / "run.json").read_bytes())
    assert len(second["attempts"]) == 12
    assert second["attempts"][:4] == first["attempts"]
    assert len({entry["job"] for entry in second["attempts"]}) == 12
    write_json(root / "lock.json", {})
    with pytest.raises(ValueError, match="lock"):
        evaluate(args)


@pytest.mark.parametrize("provider", ["anthropic", "chat", "ollama"])
@pytest.mark.parametrize("image", [None, b"image-bytes"])
def test_provider_payload(monkeypatch, provider, image):
    from evaluation import call_model

    def fake_request(request, timeout):
        sent = json.loads(request.data)
        assert sent["model"] == "approved-test"
        message, = sent["messages"]
        assert message["role"] == "user"
        if provider == "ollama":
            assert request.full_url == "http://127.0.0.1:11434/api/chat"
            assert not request.has_header("Authorization")
            assert message["content"] == "Same question"
            assert message.get("images") == (["aW1hZ2UtYnl0ZXM="] if image else None)
            assert sent["stream"] is sent["think"] is False
            assert sent["options"] == {"num_predict": 64, "temperature": 0}
            return BytesIO(b'{"message": {"content": "YES", "thinking": "Ignored"}}')
        assert message["content"][-1] == {"type": "text", "text": "Same question"}
        assert len(message["content"]) == (2 if image else 1)
        if image:
            assert "aW1hZ2UtYnl0ZXM=" in json.dumps(message["content"][0])
        raw = {"content": [{"type": "text", "text": "YES"}]} if provider == "anthropic" else {
            "choices": [{"message": {"content": "YES"}}]}
        return BytesIO(json.dumps(raw).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_request)
    assert call_model(provider, "approved-test", "Same question", image, "test-secret")["output"] == "YES"


def test_ollama_cli_checks_vision_before_inference(tmp_path, monkeypatch, capsys):
    from shelfcheck_cli import main

    root, out = tmp_path / "data", tmp_path / "run"
    generate(root, 1000, 1)
    write_json(root / "lock.json", lock(root))
    monkeypatch.delenv("SHELFCHECK_APPROVED_MODELS", raising=False)
    monkeypatch.delenv("SHELFCHECK_CHAT_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    argv = ["shelfcheck_cli", "evaluate", "--dataset", str(root), "--out", str(out),
            "--provider", "ollama", "--model", "local-test", "--request-budget", "4",
            "--ollama-max-tokens", "512"]
    monkeypatch.setattr("sys.argv", argv)
    info = {"capabilities": ["completion"], "modified_at": "initial"}
    chats = []

    def fake_request(request, timeout):
        payload = json.loads(request.data)
        assert payload["model"] == "local-test"
        if request.full_url.endswith("/api/show"):
            return BytesIO(json.dumps(info).encode())
        chats.append(payload)
        return BytesIO(b'{"message": {"content": "YES"}}')

    monkeypatch.setattr("urllib.request.urlopen", fake_request)
    with pytest.raises(SystemExit, match="1"):
        main()
    assert "does not support images" in capsys.readouterr().err
    assert not chats and not out.exists()

    info["capabilities"].append("vision")
    main()
    report = json.loads((out / "report.json").read_bytes())
    assert report["kind"] == "LOCAL MODEL"
    assert report["max_output_tokens"] == 512
    assert report["scores"]["image"]["all"]["coverage"] == 1
    assert report["scores"]["question"]["all"]["coverage"] == 1
    assert len(chats) == 4
    assert all(chat["options"]["num_predict"] == 512 for chat in chats)

    main()
    assert len(chats) == 4
    monkeypatch.setattr("sys.argv", [*argv[:-1], "256"])
    with pytest.raises(SystemExit, match="1"):
        main()
    assert "Run configuration differs" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", argv)
    info["modified_at"] = "updated"
    with pytest.raises(SystemExit, match="1"):
        main()
    assert len(chats) == 4


def test_live_retry_uses_budget_and_skips_completed(tmp_path, monkeypatch):
    root, out = tmp_path / "data", tmp_path / "run"
    generate(root, 1000, 1)
    write_json(root / "lock.json", lock(root))
    monkeypatch.setenv("SHELFCHECK_APPROVED_MODELS", "approved-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-secret")
    monkeypatch.setattr("evaluation.time.sleep", lambda seconds: None)
    seen = []

    def flaky_call(provider, model, question_text, image, secret):
        seen.append((question_text, image))
        if len(seen) == 1:
            raise TimeoutError
        return {"output": "YES", "raw": {"usage": {}}}

    monkeypatch.setattr("evaluation.call_model", flaky_call)
    args = SimpleNamespace(dataset=root, out=out, provider="anthropic", model="approved-test",
                           shuffle_seed=42, limit_pairs=None, request_budget=2, retries=2)
    evaluate(args)
    assert seen[0] == seen[1]
    args.request_budget = 5
    evaluate(args)
    state = json.loads((out / "run.json").read_bytes())
    assert len(seen) == len(state["attempts"]) == 5
    assert len(state["results"]) == 4
    assert all("error" not in response for response in state["results"].values())


def test_provider_access_failure_stops_run_and_allows_resume(tmp_path, monkeypatch):
    root, out = tmp_path / "data", tmp_path / "run"
    generate(root, 1000, 1)
    write_json(root / "lock.json", lock(root))
    monkeypatch.setenv("SHELFCHECK_APPROVED_MODELS", "approved-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-secret")
    calls = []

    def call(provider, model, question_text, image, secret):
        calls.append(image)
        if secret == "test-secret":
            raise HTTPError("https://example.test", 403, "Denied", {}, BytesIO(b"Denied"))
        return {"output": ["YES"] if len(calls) == 2 else "YES"}

    monkeypatch.setattr("evaluation.call_model", call)
    args = SimpleNamespace(dataset=root, out=out, provider="anthropic", model="approved-test",
                           shuffle_seed=42, limit_pairs=None, request_budget=5, retries=2)
    with pytest.raises(ValueError, match="Provider denied access.*HTTP 403"):
        evaluate(args)
    report = json.loads((out / "report.json").read_bytes())
    assert len(calls) == report["attempts"] == 1
    assert sum(report["scores"][mode]["all"]["missing"] for mode in ("image", "question")) == 3

    monkeypatch.setenv("ANTHROPIC_API_KEY", "corrected-test-secret")
    evaluate(args)
    report = json.loads((out / "report.json").read_bytes())
    assert calls[0] == calls[1]
    assert len(calls) == report["attempts"] == 5
    assert sum(report["scores"][mode]["all"]["invalid"] for mode in ("image", "question")) == 1
    assert sum(report["scores"][mode]["all"]["api_failure"] for mode in ("image", "question")) == 0
