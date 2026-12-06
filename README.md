# ShelfCheck — A Visual Benchmark for Retail Shelf Audits

ShelfCheck measures whether multimodal AI can audit retail shelves by testing whether its answer changes when the visual evidence changes.

Innodata Frontier AI Hackathon 2026 · Track 2 Visual Task Factory

## Run locally

Use Python 3.13 and run from the repository root. Install the requirements into a virtual environment before starting the UI; the system Python may not have Pillow installed. On Windows, use the virtual environment interpreter directly so the right dependencies are used even if activation is disabled.

```powershell
py -3.13 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m pytest -q --basetemp .test-output
```

On macOS or Linux, substitute `.venv/bin/python`. The commands below use `python` from the activated environment. Use a fresh output directory for reproduction. `generate` and `demo` reject directories containing an existing dataset or image output.

```powershell
python -m shelfcheck_cli generate --seed 1000 --pairs 12 --out reproduced/dev
python -m shelfcheck_cli generate --seed 20000 --pairs 60 --out reproduced/heldout
python -m shelfcheck_cli validate --dataset reproduced/dev --lock
python -m shelfcheck_cli validate --dataset reproduced/heldout --lock --contact reproduced/audit
python -m shelfcheck_cli evaluate --dataset reproduced/heldout --provider fixture --out reproduced/fixture --request-budget 240
python -m shelfcheck_cli demo --seed 43 --out reproduced/demo
```

The seed is the first pair's seed. Each subsequent pair increments it by one and cycles through position, adjacency, and count. Use a multiple of three for equal skill counts. Default benchmark splits use seeds **1000–1011** and **20000–20059**. On the verified environment, the held-out manifest SHA-256 is `c6645e416883036753b714e2878d2ce51e0e1e7935891b325fa4f49239acae57`. The manifest binds every PNG hash. Different Pillow or Python builds can change PNG encoding.

## Run one pair in your browser

Start the UI from the repository root using the same Python environment. On Windows, if you did not activate the environment, run:

```powershell
.venv/Scripts/python.exe -m shelfcheck_ui
```

Open [ShelfCheck on localhost](http://127.0.0.1:8765). Choose a saved example or generate a fresh pair, then reveal the answer key or run an evaluation. The scripted demo submits the same sample answer for both images. The Ollama option sends them to a local vision model and includes a question-only control. The default model is `qwen3-vl:2b`. Read the replies and grades next to the images. Use the command-line instructions for full benchmark runs and saved reports.

## Judge materials

- [Three-pair development gallery](samples/index.html)
- [Held-out manifest](datasets/heldout/manifest.json) and [scoring lock](datasets/heldout/lock.json)
- [18-pair gallery and contact sheets](audit/index.html), [visual audit observations](audit/observations.md), and [test output](test-evidence.txt)
- [Fixture report](results/fixture/report.json) and [raw fixture run](results/fixture/run.json)
- [Technical report](REPORT.md) and [90-second demo script](DEMO.md)
- [Opening demo gallery](demo/opening/browse/index.html) and [fresh demo gallery](demo/fresh/browse/index.html)

## Evaluate a local vision model with Ollama

The `--provider` option selects the API. Choose `ollama` for a local vision model, `anthropic` for Anthropic Messages, or `chat` for a hosted OpenAI-compatible gateway. The `fixture` provider exercises the scorer with scripted responses.

Start Ollama and pull an image-capable model such as `qwen3-vl:2b`. ShelfCheck checks that the selected model supports images and uses the local Ollama API at `127.0.0.1:11434` without an API key. Run from this repository using the Python environment set up above. [Ollama vision model](https://ollama.com/library/qwen3-vl:2b)

```powershell
ollama pull qwen3-vl:2b
python -m shelfcheck_cli evaluate --dataset datasets/dev --provider ollama --model qwen3-vl:2b --limit-pairs 1 --request-budget 12 --ollama-max-tokens 512 --out results/ollama-qwen3-vl-smoke
```

Open `results/ollama-qwen3-vl-smoke/report.json` and check that both conditions have valid-answer coverage. For a full local benchmark, use `datasets/heldout`, omit `--limit-pairs`, set `--request-budget 240`, and choose a fresh output directory. Ollama reports are labeled `LOCAL MODEL`. Confirm the competition’s model eligibility before including a local benchmark as official evidence.

The local Qwen example uses a higher token limit because the downloaded variant can spend the entire default 64-token budget on reasoning. The scorer reads the final answer field. Keep the same token limit when resuming, and record the limit when comparing models.

## Evaluate organizer-approved hosted models

Organizer-approved model results are pending. The public organizer material says registered participants receive target models, interfaces, limits, and submission formats. Enter those confirmed values and the event credential in your shell. Keep credentials out of the repository and command arguments. [Organizer resources and rules](https://hack2skill.com/event/innodata?sectionid=6aeb0aaf6808a5c6d6557fbe)

Set `SHELFCHECK_APPROVED_MODELS` to the comma-separated confirmed model IDs. Set `SHELFCHECK_MODEL_1` to the first exact ID and `SHELFCHECK_PROVIDER_1` to `anthropic` for Anthropic Messages or `chat` for an approved OpenAI-compatible Chat Completions gateway. Anthropic uses `ANTHROPIC_API_KEY`. The chat gateway uses `SHELFCHECK_CHAT_API_KEY` and `SHELFCHECK_CHAT_URL` for its HTTPS API endpoint. Use the same gateway configuration throughout a run.

```powershell
python -m shelfcheck_cli evaluate --dataset datasets/dev --provider $env:SHELFCHECK_PROVIDER_1 --model $env:SHELFCHECK_MODEL_1 --limit-pairs 1 --request-budget 12 --retries 1 --out results/live-model-1-smoke
python -m shelfcheck_cli evaluate --dataset datasets/heldout --provider $env:SHELFCHECK_PROVIDER_1 --model $env:SHELFCHECK_MODEL_1 --request-budget 240 --retries 1 --out results/live-model-1
```

If the event budget permits a second model, set the corresponding confirmed `SHELFCHECK_MODEL_2` and `SHELFCHECK_PROVIDER_2` values and run:

```powershell
python -m shelfcheck_cli evaluate --dataset datasets/dev --provider $env:SHELFCHECK_PROVIDER_2 --model $env:SHELFCHECK_MODEL_2 --limit-pairs 1 --request-budget 12 --retries 1 --out results/live-model-2-smoke
python -m shelfcheck_cli evaluate --dataset datasets/heldout --provider $env:SHELFCHECK_PROVIDER_2 --model $env:SHELFCHECK_MODEL_2 --request-budget 240 --retries 1 --out results/live-model-2
```

Run the development smoke command first. Check its coverage and inspect provider usage in `run.json`. Multiply the smoke total by 20 for a first full-run token estimate, since each mode grows from 6 to 120 cases. Apply event rates to the input, cached input and output usage categories, then include headroom for retry charges. There is no observed cost estimate until the event model IDs, rates, and live smoke usage are available. Lower the request caps if the remaining event allotment is smaller. At the shown caps the maximum is 252 attempts per model including smoke and 504 for both models.

Each cap is cumulative within its output directory and includes retries. To resume, repeat the same command. Completed responses, including invalid tokens, remain scored as observed. API failures are eligible for another attempt within the cap. Increase the cap only within the event allotment. The journal records each attempt before sending and reserves that attempt if the process is interrupted. Reports use planned denominators, so a capped run shows missing responses and reduced coverage. Do not use the development smoke report as held-out evidence.

An HTTP 401 or 403 stops the current run and saves its partial report. Once credentials or access are corrected, repeat the command with the same output directory to resume within the remaining budget.
