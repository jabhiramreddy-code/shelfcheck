"""Run ShelfCheck's local browser interface with python -m shelfcheck_ui."""
import argparse
import json
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

from evaluation import evaluate, grade, lock, score
from shelfcheck import SKILLS, generate, validate, write_json

ROOT = Path(__file__).resolve().parent
SKILL_LABELS = {"position": "Position", "adjacency": "Adjacency", "count": "Count"}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


class RequestError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Pair:
    root: Path
    spec: dict

    def view(self, public_id):
        return {
            "id": public_id,
            "seed": self.spec["seed"],
            "skill": self.spec["skill"],
            "question": self.spec["cases"][0]["question"],
            "cases": [
                {"id": case["id"], "image_url": f"/images/{public_id}/{case['id']}.png",
                 "reference": case["accepted"][0]}
                for case in self.spec["cases"]
            ],
        }


class ShelfCheck:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        root = ROOT / "datasets" / "dev"
        pairs = validate(root)["pairs"]
        self.examples = {}
        for skill in SKILLS:
            spec = next(pair for pair in pairs if pair["skill"] == skill)
            self.examples[spec["id"]] = Pair(root, spec)
        self.generated = {}
        self.inference = Lock()

    def get_examples(self):
        return {"examples": [
            {"id": public_id, "seed": pair.spec["seed"], "skill": pair.spec["skill"],
             "label": SKILL_LABELS[pair.spec["skill"]]}
            for public_id, pair in self.examples.items()
        ]}

    def load_pair(self, payload):
        source = payload.get("source")
        if source == "example":
            public_id = payload.get("example_id")
            pair = self.find_pair(self.examples, public_id)
        elif source == "generated":
            seed, skill = payload.get("seed"), payload.get("skill")
            if type(seed) is not int or abs(seed) > 2**53 - 1:
                raise ValueError("Enter a whole-number seed between -9007199254740991 and 9007199254740991.")
            if skill not in SKILLS:
                raise ValueError("Choose position, adjacency, or count.")
            public_id = uuid4().hex
            root = self.data_dir / public_id
            index = SKILLS.index(skill)
            generate(root, seed - index, index + 1)
            spec = validate(root)["pairs"][index]
            write_json(root / "lock.json", lock(root))
            pair = Pair(root, spec)
            self.generated[public_id] = pair
        else:
            raise ValueError("Choose an existing example or generate a pair.")
        return pair.view(public_id)

    @staticmethod
    def find_pair(pairs, public_id):
        if not isinstance(public_id, str) or public_id not in pairs:
            raise RequestError(HTTPStatus.NOT_FOUND, "That pair is unavailable. Load a pair again.")
        return pairs[public_id]

    def get_pair(self, public_id):
        if isinstance(public_id, str) and public_id in self.examples:
            return self.examples[public_id]
        return self.find_pair(self.generated, public_id)

    def image(self, public_id, filename):
        pair = self.get_pair(public_id)
        for case in pair.spec["cases"]:
            if filename == f"{case['id']}.png":
                return (pair.root / case["image"]).read_bytes()
        raise RequestError(HTTPStatus.NOT_FOUND, "Image is unavailable.")

    def run_pair(self, payload):
        pair = self.get_pair(payload.get("pair_id"))
        spec = pair.spec
        provider = payload.get("provider")
        if provider == "demo":
            first = spec["cases"][0]["accepted"][0]
            results = {f"image/{case['id']}": {"output": first} for case in spec["cases"]}
            metrics = score([spec], results, "image")["all"]
            details = {}
        elif provider == "ollama":
            model = payload.get("model", "qwen3-vl:2b")
            if not isinstance(model, str) or not model.strip() or len(model) > 200:
                raise ValueError("Enter the name of an installed Ollama vision model.")
            model = model.strip()
            results, report = self.run_ollama(pair, model)
            metrics = report["scores"]["image"]["all"]
            details = {"model": model, "question_only": report["scores"]["question"]["all"]}
        else:
            raise ValueError("Choose Demo or Ollama.")

        cases = []
        for case in spec["cases"]:
            record = results.get(f"image/{case['id']}")
            output = (record or {}).get("output")
            cases.append({"id": case["id"], "reference": case["accepted"][0],
                          "response": output if isinstance(output, str) and output.strip() else None,
                          "status": grade(case, spec["skill"], record),
                          "error": (record or {}).get("error")})
        return {"provider": provider, "cases": cases, "metrics": metrics, **details}

    def run_ollama(self, pair, model):
        if not self.inference.acquire(blocking=False):
            raise RequestError(HTTPStatus.CONFLICT, "Ollama is already running a pair. Wait for it to finish.")
        try:
            with TemporaryDirectory(prefix="run-", dir=self.data_dir) as directory:
                out = Path(directory)
                evaluate(SimpleNamespace(
                    dataset=pair.root, out=out, pair_id=pair.spec["id"], limit_pairs=None,
                    provider="ollama", model=model, ollama_max_tokens=512,
                    request_budget=4, retries=0, shuffle_seed=20261127,
                ))
                results = json.loads((out / "run.json").read_bytes())["results"]
                return results, json.loads((out / "report.json").read_bytes())
        finally:
            self.inference.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    @property
    def app(self):
        return self.server.app

    def respond(self, status, content_type, body):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_response(self, status, data):
        self.respond(status, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))

    def check_host(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        hosts = (f"localhost:{port}", f"127.0.0.1:{port}")
        if port == 80:
            hosts += ("localhost", "127.0.0.1")
        if host not in hosts:
            raise RequestError(HTTPStatus.FORBIDDEN, "Open ShelfCheck using its localhost URL.")
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            raise RequestError(HTTPStatus.FORBIDDEN, "The request must come from the ShelfCheck page.")

    def read_payload(self):
        if self.headers.get_content_type() != "application/json":
            raise RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send a JSON request.")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("Send a JSON object.") from error
        if not 0 < size <= 4096:
            raise ValueError("Send a JSON object up to 4096 bytes.")
        try:
            payload = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError) as error:
            raise ValueError("Send a valid JSON object.") from error
        if not isinstance(payload, dict):
            raise ValueError("Send a JSON object.")
        return payload

    def do_GET(self):
        try:
            self.check_host()
            path = self.path.partition("?")[0]
            if path in STATIC:
                filename, content_type = STATIC[path]
                self.respond(HTTPStatus.OK, content_type, (ROOT / "ui" / filename).read_bytes())
            elif path == "/api/examples":
                self.json_response(HTTPStatus.OK, self.app.get_examples())
            elif path.startswith("/images/") and path.count("/") == 3:
                _, _, public_id, filename = path.split("/")
                self.respond(HTTPStatus.OK, "image/png", self.app.image(public_id, filename))
            else:
                raise RequestError(HTTPStatus.NOT_FOUND, "Page is unavailable.")
        except RequestError as error:
            self.json_response(error.status, {"error": str(error)})
        except FileNotFoundError:
            self.json_response(HTTPStatus.NOT_FOUND, {"error": "The requested file is unavailable."})

    def do_POST(self):
        try:
            self.check_host()
            if self.path == "/api/pair":
                result = self.app.load_pair(self.read_payload())
            elif self.path == "/api/evaluate":
                result = self.app.run_pair(self.read_payload())
            else:
                raise RequestError(HTTPStatus.NOT_FOUND, "Page is unavailable.")
            self.json_response(HTTPStatus.OK, result)
        except RequestError as error:
            self.json_response(error.status, {"error": str(error)})
        except ValueError as error:
            self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except OSError as error:
            self.log_error("%s", error)
            self.json_response(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "The local request failed. Check the terminal."})


def create_server(data_dir, port=8765):
    app = ShelfCheck(Path(data_dir))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = False
    server.app = app
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        with TemporaryDirectory(prefix="shelfcheck-ui-") as directory, create_server(directory, args.port) as server:
            print(f"Open http://127.0.0.1:{server.server_port} (press Ctrl+C to stop)", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError) as error:
        parser.exit(1, f"ShelfCheck: {error}\n")


if __name__ == "__main__":
    main()
