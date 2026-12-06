"""Scoring and independent, resumable model requests."""
import base64
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager

from shelfcheck import SKILLS, digest, validate, write_json

RULES = {
    "normalization": "Strip surrounding whitespace and uppercase. Require an exact allowed token.",
    "image_accuracy": "Correct responses divided by planned images. Invalid, failed, and missing score zero.",
    "paired_accuracy": "Pairs with both responses correct divided by planned pairs.",
    "coverage": "Valid answers divided by planned images. Pair coverage requires two valid answers.",
    "baseline": "Return YES for both binary cases and TOP for both count cases.",
}
MODES = ("image", "question")
SETTINGS = {"max_tokens": 64, "temperature": 0, "timeout_seconds": 45}
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_SETTINGS = {"think": False, "timeout_seconds": 120}
RUN_KINDS = {"fixture": "FIXTURE ONLY", "ollama": "LOCAL MODEL", "anthropic": "LIVE", "chat": "LIVE"}


def lock(root):
    return {"manifest_sha256": digest((root / "manifest.json").read_bytes()), "scoring": RULES}


def grade(case, skill, record):
    if record is None:
        return "missing"
    if "error" in record:
        return "api_failure"
    output = record.get("output")
    if not isinstance(output, str):
        return "invalid"
    token = output.strip().upper()
    allowed = ("TOP", "BOTTOM") if skill == "count" else ("YES", "NO")
    if token not in allowed:
        return "invalid"
    return "correct" if token in case["accepted"] else "wrong"


def score(pairs, results, mode):
    report = {}
    for skill in ("all", *SKILLS):
        groups = []
        for pair in pairs:
            if skill == "all" or pair["skill"] == skill:
                groups.append([
                    grade(case, pair["skill"], results.get(f"{mode}/{case['id']}"))
                    for case in pair["cases"]
                ])
        statuses = [status for group in groups for status in group]
        valid = ("correct", "wrong")
        counts = {status: statuses.count(status)
                  for status in (*valid, "invalid", "api_failure", "missing")}
        paired = groups.count(["correct", "correct"])
        covered = sum(all(status in valid for status in group) for group in groups)
        report[skill] = dict(
            images=len(statuses), pairs=len(groups), **counts, paired_correct=paired,
            per_image_accuracy=counts["correct"]/len(statuses) if statuses else None,
            paired_accuracy=paired/len(groups) if groups else None,
            coverage=sum(counts[s] for s in valid)/len(statuses) if statuses else None,
            paired_coverage=covered/len(groups) if groups else None,
        )
    return report


def baseline(pairs):
    return score(pairs, {
        f"baseline/{case['id']}": {"output": "TOP" if pair["skill"] == "count" else "YES"}
        for pair in pairs for case in pair["cases"]
    }, "baseline")


def post_json(url, payload, *, timeout, headers=None):
    headers = {**(headers or {}), "Content-Type": "application/json"}
    request = urllib.request.Request(url, json.dumps(payload).encode(), headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def check_ollama_model(model):
    if not model:
        raise ValueError("Set --model to an installed Ollama vision model")
    try:
        info = post_json(f"{OLLAMA_URL}/api/show", {"model": model}, timeout=10)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ValueError(f"Ollama model {model!r} is missing. Run ollama pull {model}.") from error
        raise
    except OSError as error:
        raise ValueError(f"Could not reach Ollama at {OLLAMA_URL}. Start Ollama and retry.") from error
    if info.get("remote_host") or info.get("remote_model"):
        raise ValueError(f"Ollama model {model!r} uses a remote host. Choose a local vision model.")
    if "vision" not in info.get("capabilities", []):
        raise ValueError(f"Ollama model {model!r} does not support images. Choose a vision model.")
    return info


def message_content(message):
    if not isinstance(message, dict):
        raise ValueError("Provider response has an invalid message")
    return message.get("content") or ""


def call_model(provider, model, question, image, secret, *, ollama_max_tokens=SETTINGS["max_tokens"]):
    encoded = base64.b64encode(image).decode("ascii") if image is not None else None
    if provider == "ollama":
        message = {"role": "user", "content": question}
        if encoded:
            message["images"] = [encoded]
        payload = {
            "model": model,
            "messages": [message],
            "stream": False,
            "think": OLLAMA_SETTINGS["think"],
            "options": {"num_predict": ollama_max_tokens, "temperature": SETTINGS["temperature"]},
        }
        raw = post_json(f"{OLLAMA_URL}/api/chat", payload, timeout=OLLAMA_SETTINGS["timeout_seconds"])
        return {"output": message_content(raw["message"]), "raw": raw}

    settings = {key: SETTINGS[key] for key in ("max_tokens", "temperature")}
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers = {"x-api-key": secret, "anthropic-version": "2023-06-01"}
        content = [{"type": "text", "text": question}]
        if encoded:
            content.insert(0, {"type": "image", "source": {
                "type": "base64", "media_type": "image/png", "data": encoded}})
    else:
        url = os.getenv("SHELFCHECK_CHAT_URL", "https://api.openai.com/v1/chat/completions")
        if not url.startswith("https://"):
            raise ValueError("SHELFCHECK_CHAT_URL must use HTTPS")
        headers = {"Authorization": f"Bearer {secret}"}
        content = [{"type": "text", "text": question}]
        if encoded:
            content.insert(0, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}})
    payload = {"model": model, "messages": [{"role": "user", "content": content}], **settings}
    raw = post_json(url, payload, timeout=SETTINGS["timeout_seconds"], headers=headers)
    if provider == "anthropic":
        output = "\n".join(part["text"] for part in raw["content"] if part["type"] == "text")
    else:
        output = message_content(raw["choices"][0]["message"])
    return {"output": output, "raw": raw}


@contextmanager
def journal(path):
    """Allow one writer and discard an interrupted, incomplete final line."""
    with path.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        events = []
        for line in stream:
            if not line.endswith(b"\n"):
                stream.truncate(stream.tell() - len(line))
                break
            events.append(json.loads(line))

        def append(event):
            stream.write(json.dumps(event).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())

        yield events, append


def evaluate(args):
    ollama_max_tokens = getattr(args, "ollama_max_tokens", None)
    if ollama_max_tokens is not None and args.provider != "ollama":
        raise ValueError("--ollama-max-tokens requires --provider ollama")
    root = args.dataset
    manifest = validate(root)
    protocol = lock(root)
    lock_path = root / "lock.json"
    if not lock_path.exists() or json.loads(lock_path.read_bytes()) != protocol:
        raise ValueError("Dataset or scoring lock missing or mismatched")
    pairs = manifest["pairs"]
    pair_id = getattr(args, "pair_id", None)
    if pair_id is not None:
        if args.limit_pairs is not None:
            raise ValueError("Choose a specific pair or a limit per skill")
        pairs = [pair for pair in pairs if pair["id"] == pair_id]
        if not pairs:
            raise ValueError(f"Unknown dataset pair: {pair_id}")
    elif args.limit_pairs:
        pairs = [pair for skill in SKILLS
                 for pair in [item for item in pairs if item["skill"] == skill][:args.limit_pairs]]
    jobs = [(mode, pair, case) for pair in pairs for case in pair["cases"] for mode in MODES]
    random.Random(args.shuffle_seed).shuffle(jobs)
    model = args.model or ("fixture-v1" if args.provider == "fixture" else "")
    secret = None
    if args.provider in ("anthropic", "chat"):
        approved = os.getenv("SHELFCHECK_APPROVED_MODELS", "").split(",")
        if not model or model not in {value.strip() for value in approved}:
            raise ValueError("Set --model to an organizer-confirmed ID in SHELFCHECK_APPROVED_MODELS")
        key = "ANTHROPIC_API_KEY" if args.provider == "anthropic" else "SHELFCHECK_CHAT_API_KEY"
        secret = os.getenv(key)
        if not secret:
            raise ValueError(f"Missing {key}")
    if args.provider != "fixture" and args.request_budget is None:
        raise ValueError("Model runs require --request-budget")
    budget = args.request_budget if args.request_budget is not None else len(jobs)
    config = dict(protocol=protocol, provider=args.provider, model=model, settings=SETTINGS,
                  shuffle_seed=args.shuffle_seed, limit_pairs_per_skill=args.limit_pairs,
                  chat_url=(os.getenv("SHELFCHECK_CHAT_URL", "https://api.openai.com/v1/chat/completions")
                            if args.provider == "chat" else None))
    if pair_id is not None:
        config["pair_id"] = pair_id
    if args.provider == "ollama":
        info = check_ollama_model(model)
        config["ollama"] = {"url": OLLAMA_URL, **OLLAMA_SETTINGS, "model_modified_at": info.get("modified_at")}
        if ollama_max_tokens is not None and ollama_max_tokens != SETTINGS["max_tokens"]:
            config["ollama"]["max_tokens"] = ollama_max_tokens
    args.out.mkdir(parents=True, exist_ok=True)
    with journal(args.out / "journal.jsonl") as (events, append):
        execute(args, root, pairs, jobs, model, secret, budget, config, events, append)


def execute(args, root, pairs, jobs, model, secret, budget, config, events, append):
    state = dict(config=config, attempts=[], results={}, commands=[])
    if events and events[0] != {"config": config}:
        raise ValueError("Run configuration differs from saved run")
    if not events:
        append({"config": config})
    for event in events[1:]:
        if "command" in event:
            state["commands"].append(event["command"])
        elif "start" in event:
            entry = {"job": event["start"], "error": "interrupted"}
            state["attempts"].append(entry)
            state["results"][entry["job"]] = {"error": "interrupted"}
        else:
            entry = state["attempts"][-1]
            entry.pop("error")
            entry.update(event["reply"])
            state["results"][entry["job"]] = event["reply"]
    command = {"argv": sys.argv, "request_budget": budget, "retries": args.retries}
    state["commands"].append(command)
    append({"command": command})
    results = state["results"]
    ollama_config = config.get("ollama", {})
    model_options = {"ollama_max_tokens": ollama_config["max_tokens"]} if "max_tokens" in ollama_config else {}
    access_error = None
    for mode, pair, case in jobs:
        if access_error is not None or len(state["attempts"]) >= budget:
            break
        job_id = f"{mode}/{case['id']}"
        if job_id in results and "error" not in results[job_id]:
            continue
        for attempt in range(args.retries + 1):
            if len(state["attempts"]) >= budget:
                break
            entry = {"job": job_id, "error": "interrupted"}
            state["attempts"].append(entry)
            results[job_id] = entry.copy()
            append({"start": job_id})
            try:
                if args.provider == "fixture":
                    token = "TOP" if pair["skill"] == "count" else "YES"
                    if mode == "image" and int(case["id"][:4], 16) % 4:
                        token = case["accepted"][0]
                    reply = {"output": token}
                else:
                    image = (root / case["image"]).read_bytes() if mode == "image" else None
                    reply = call_model(args.provider, model, case["question"], image, secret, **model_options)
            except urllib.error.HTTPError as error:
                reply = {"error": f"HTTP {error.code}", "raw": error.read().decode("utf-8", "replace")}
                retry = error.code in (408, 429) or error.code >= 500
                if error.code in (401, 403):
                    access_error = reply["error"]
            except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
                reply = {"error": type(error).__name__}
                retry = isinstance(error, OSError)
            if "error" not in reply:
                entry.pop("error")
            entry.update(reply)
            results[job_id] = reply
            append({"reply": reply})
            if "error" not in reply or not retry:
                break
            if attempt < args.retries and len(state["attempts"]) < budget:
                time.sleep(min(2 ** attempt, 8))
    write_json(args.out / "run.json", state)
    examples = []
    for mode, pair, case in jobs:
        record = results.get(f"{mode}/{case['id']}")
        status = grade(case, pair["skill"], record)
        if status in ("wrong", "invalid", "api_failure"):
            examples.append(dict(mode=mode, skill=pair["skill"], case=case["id"],
                                 status=status, question=case["question"], expected=case["accepted"],
                                 edit=pair["edit"], image=case["image"],
                                 response=record.get("output", record.get("error"))))
    report = dict(model=model, kind=RUN_KINDS[args.provider],
                  attempts=len(state["attempts"]), budget=budget,
                  scores={mode: score(pairs, results, mode) for mode in MODES},
                  constant_baseline=baseline(pairs), failure_examples=examples)
    if args.provider == "ollama":
        report["max_output_tokens"] = ollama_config.get("max_tokens", SETTINGS["max_tokens"])
    write_json(args.out / "report.json", report)
    for mode in MODES:
        print(mode, report["scores"][mode]["all"])
    print(f"{report['kind']} | {len(state['attempts'])}/{budget} attempts")
    if access_error is not None:
        raise ValueError(f"Provider denied access ({access_error}). Check credentials and model access, then resume the saved run.")
