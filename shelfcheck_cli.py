"""Command-line entry point. Run with python -m shelfcheck_cli."""
import argparse
import html
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from shelfcheck import SKILLS, generate, validate, write_json

from evaluation import evaluate, grade, lock


def contact(root, manifest, output, per_skill, *, reveal=False):
    output.mkdir(parents=True, exist_ok=True)
    sections = []
    for skill in SKILLS:
        selected = [pair for pair in manifest["pairs"] if pair["skill"] == skill][:per_skill]
        sections.append(f"<h2>{skill.capitalize()}</h2>")
        for offset in range(0, len(selected), 3):
            chunk = selected[offset:offset+3]
            sheet = Image.new("RGB", (960, 324 * len(chunk)), "#f6f3ec")
            draw = ImageDraw.Draw(sheet)
            for row, pair in enumerate(chunk):
                top = row * 324
                draw.text((10, top+4), f"{pair['id']}  |  {pair['cases'][0]['question']}",
                          "#182725", font=ImageFont.load_default(size=15))
                cards = []
                for col, case in enumerate(pair["cases"]):
                    x = col * 480
                    with Image.open(root / case["image"]) as img:
                        sheet.paste(img.resize((480, 270), Image.Resampling.LANCZOS), (x, top+26))
                    draw.text((x+10, top+299), f"{case['id']}  |  {case['accepted'][0]}",
                              "#182725", font=ImageFont.load_default(size=15))
                    name = f"{case['id']}.png"
                    (output / name).write_bytes((root / case["image"]).read_bytes())
                    cards.append(f'<figure><a href="{name}"><img src="{name}" alt="Shelf {col+1}"></a>'
                                 f'<figcaption>{case["id"]} · {case["accepted"][0]}</figcaption></figure>')
                sections.append(f"<article><h3>{pair['id']}</h3>"
                                f"<p>{html.escape(pair['cases'][0]['question'])}</p>"
                                f"<div class='pair'>{''.join(cards)}</div>"
                                + ('<button type="button">Reveal reference answers</button>'
                                   if reveal else "") + "</article>")
            sheet.save(output / f"{skill}-{offset//3+1}.png")
    (output / "index.html").write_text("""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>ShelfCheck samples</title>
<style>body{background:#f6f3ec;color:#182725;font:17px system-ui;margin:32px auto;max-width:1200px;padding:0 16px}
article{border-top:1px solid #95aaa1;padding:12px 0 24px}.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
figure{margin:0}img{width:100%;height:auto}figcaption{font:14px monospace;padding-top:6px}
@media(max-width:600px){.pair{grid-template-columns:1fr}}</style>
<h1>ShelfCheck sample pairs</h1><p>Select an image to inspect its original resolution.</p>
""" + "\n".join(sections) + ("""
<style>article:not(.revealed) figcaption{visibility:hidden}
button{margin-top:12px;padding:8px 12px;font:inherit;cursor:pointer}</style>
<script>
for (const button of document.querySelectorAll("article button")) {
  button.addEventListener("click", () => {
    button.closest("article").classList.add("revealed");
    button.hidden = true;
  });
}
</script>
""" if reveal else "") + "</html>", encoding="utf-8")


def positive(value):
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return parsed


def main():
    parser = argparse.ArgumentParser(description="ShelfCheck retail shelf benchmark")
    commands = parser.add_subparsers(dest="command", required=True)
    gen = commands.add_parser("generate")
    gen.add_argument("--out", type=Path, required=True)
    gen.add_argument("--seed", type=int, required=True)
    gen.add_argument("--pairs", type=positive, required=True)
    check = commands.add_parser("validate")
    check.add_argument("--dataset", type=Path, required=True)
    check.add_argument("--lock", action="store_true")
    check.add_argument("--contact", type=Path)
    check.add_argument("--contact-per-skill", type=positive, default=6)
    run = commands.add_parser("evaluate")
    run.add_argument("--dataset", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--provider", choices=("fixture", "ollama", "anthropic", "chat"), required=True,
                     help="Offline fixture, local Ollama, hosted Anthropic, or an OpenAI-compatible gateway")
    run.add_argument("--model")
    run.add_argument("--ollama-max-tokens", type=positive, help="Override the 64-token output limit for Ollama")
    run.add_argument("--shuffle-seed", type=int, default=20261127)
    run.add_argument("--limit-pairs", type=positive, help="Smoke test pairs per skill")
    run.add_argument("--request-budget", type=positive)
    run.add_argument("--retries", type=int, choices=range(5), default=2)
    dem = commands.add_parser("demo")
    dem.add_argument("--seed", type=int, default=42)
    dem.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command in ("generate", "demo"):
            if (args.out / "lock.json").exists():
                raise ValueError("Choose a new output directory for generation")
            generate(args.out, args.seed, args.pairs if args.command == "generate" else 1)
            if args.command == "demo":
                manifest = validate(args.out)
                contact(args.out, manifest, args.out / "browse", 1, reveal=True)
                pair = manifest["pairs"][0]
                print(pair["cases"][0]["question"])
                fixed = pair["cases"][0]["accepted"][0]
                for case in pair["cases"]:
                    print(case["image"], "reference", case["accepted"][0],
                          f"| response {fixed}: {grade(case, pair['skill'], {'output': fixed})}")
        elif args.command == "validate":
            manifest = validate(args.dataset)
            if args.contact:
                contact(args.dataset, manifest, args.contact, args.contact_per_skill)
            if args.lock:
                path = args.dataset / "lock.json"
                protocol = lock(args.dataset)
                if path.exists() and json.loads(path.read_bytes()) != protocol:
                    raise ValueError("Existing lock differs")
                write_json(path, protocol)
                print(protocol["manifest_sha256"])
            print(f"Validated {len(manifest['pairs'])} pairs")
        else:
            evaluate(args)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f"ShelfCheck: {error}\n")


if __name__ == "__main__":
    main()

