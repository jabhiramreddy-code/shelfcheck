"""ShelfCheck scene generation and integrity checks."""
import hashlib
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SKILLS = ("position", "adjacency", "count")
PRODUCTS = ("VELTO", "NORVI", "UMBERA", "TAVEN", "MELLOX", "KIRVA", "SOVEN", "BRINTO")
COLORS = ("#bd725c", "#60939a", "#d8ac60", "#7d8ab7", "#8eaa71", "#ba86a9", "#b48a68", "#7e9fbb")
SIZE = (960, 540)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def question(rule):
    target = rule["target"]
    skill = rule["skill"]
    if skill == "count":
        return f"Which shelf has more {target} packages? Reply with TOP or BOTTOM only."
    other = rule["other"]
    shelf = ("top", "bottom")[rule["row"]]
    if skill == "position":
        return f"On the {shelf} shelf, is {target} to the left of {other}? Reply with YES or NO only."
    return f"The {shelf} shelf requires {target} and {other} to be immediately next to each other. Does it comply? Reply with YES or NO only."


def answer(scene, rule):
    target = rule["target"]
    if rule["skill"] == "count":
        top, bottom = (row.count(target) for row in scene)
        if top == bottom:
            raise ValueError("Count question has a tie")
        return "TOP" if top > bottom else "BOTTOM"
    row = scene[rule["row"]]
    other = rule["other"]
    if row.count(target) != 1 or row.count(other) != 1:
        raise ValueError("Target products must each appear once on the queried shelf")
    a, b = row.index(target), row.index(other)
    correct = a < b if rule["skill"] == "position" else abs(a - b) == 1
    return "YES" if correct else "NO"


def swapped(scene, edit):
    first, second = edit
    result = [row.copy() for row in scene]
    r, c = first
    s, d = second
    result[r][c], result[s][d] = result[s][d], result[r][c]
    return result


def make_pair(seed, skill):
    rng = random.Random(seed)
    target, other, *fillers = rng.sample(PRODUCTS, len(PRODUCTS))
    scene = [rng.choices(fillers, k=6) for _ in range(2)]
    row = rng.randrange(2)
    rule = {"skill": skill, "target": target}
    if skill == "count":
        for shelf in scene:
            shelf[rng.randrange(6)] = target
        row = 1 - row if rng.randrange(2) else row
        extra = rng.choice([i for i in range(6) if scene[row][i] != target])
        destination = rng.choice([i for i in range(6) if scene[1-row][i] != target])
        scene[row][extra] = target
        edit = [[row, extra], [1-row, destination]]
    else:
        rule.update(row=row, other=other)
        if skill == "position":
            a, b = rng.sample(range(6), 2)
            destination = b
        else:
            a = rng.randrange(6)
            b = rng.choice([i for i in range(6) if abs(i - a) == 1])
            destination = rng.choice([i for i in range(6) if abs(i - a) > 1])
        scene[row][a], scene[row][b] = target, other
        edit = [[row, a if skill == "position" else b], [row, destination]]
    scenes = [scene, swapped(scene, edit)]
    if rng.randrange(2):
        scenes.reverse()
    return rule, edit, scenes


def render(scene):
    image = Image.new("RGB", SIZE, "#e9e4db")
    draw = ImageDraw.Draw(image)
    boxes = []

    def label(center, value, size, bounds, color="#182725"):
        font = ImageFont.load_default(size=size)
        box = draw.textbbox(center, value, font=font, anchor="mm")
        if not (bounds[0] <= box[0] <= box[2] <= bounds[2]
                and bounds[1] <= box[1] <= box[3] <= bounds[3]):
            raise ValueError(f"Text does not fit: {value}")
        draw.text(center, value, color, font=font, anchor="mm")

    label((480, 35), "SHELFCHECK  /  RETAIL DISPLAY", 25, (20, 8, 940, 60))
    for row, products in enumerate(scene):
        base = 248 + 224 * row
        draw.rounded_rectangle((25, base-166, 934, base+27), 12, fill="#f7f4ed")
        draw.rectangle((25, base, 934, base+27), fill="#345451")
        label((78, base+13), ("TOP", "BOTTOM")[row], 17, (28, base, 126, base+27), "white")
        for col, product in enumerate(products):
            index = PRODUCTS.index(product)
            x = 105 + 150 * col
            width = 92 + 7 * (index % 4)
            height = 104 + 11 * index % 47
            left, top, right = x-width//2, base-height, x+width//2
            box = (left, top, right, base-1)
            if not (0 <= left < right < SIZE[0] and 0 <= top < base-1 < SIZE[1]):
                raise ValueError("Product clips the image")
            if any(left <= r and l <= right and top <= b and t <= base-1 for l,t,r,b in boxes):
                raise ValueError("Products overlap")
            boxes.append(box)
            color = COLORS[index]
            style = index % 4
            if style == 0:
                draw.rectangle(box, fill=color, outline="#27322c", width=2)
            elif style == 1:
                draw.rounded_rectangle(box, 16, fill=color, outline="#27322c", width=2)
                draw.rectangle((left+12, top, right-12, top+12), fill="#27322c")
            elif style == 2:
                draw.polygon([(left+12, top), (right-12, top), (right, top+24),
                              (right, base-1), (left, base-1), (left, top+24)],
                             fill=color, outline="#27322c", width=2)
            else:
                draw.rounded_rectangle(box, 7, fill=color, outline="#27322c", width=2)
                draw.line((left, top+12, right, top+12), fill="#27322c", width=3)
            band = (left+4, base-69, right-4, base-34)
            draw.rounded_rectangle(band, 5, fill="#fffaf0")
            label((x, base-51), product, 19, band)
    return image


def generate(root, seed, count):
    if count < 1:
        raise ValueError("Pair count must be positive")
    if (root / "manifest.json").exists() or (root / "lock.json").exists():
        raise ValueError(f"Dataset already exists at {root}. Choose a fresh output directory.")
    try:
        (root / "images").mkdir(parents=True)
    except FileExistsError as error:
        raise ValueError(f"Image output already exists at {root}. Choose a fresh output directory.") from error
    pairs = []
    for offset in range(count):
        case_seed = seed + offset
        skill = SKILLS[offset % len(SKILLS)]
        rule, edit, scenes = make_pair(case_seed, skill)
        pair_id = f"p{case_seed}"
        cases = []
        for variant, scene in enumerate(scenes):
            case_id = digest(f"ShelfCheck/v1/{case_seed}/{variant}".encode())[:20]
            path = f"images/{case_id}.png"
            render(scene).save(root / path)
            cases.append(dict(id=case_id, image=path, scene=scene, question=question(rule),
                              accepted=[answer(scene, rule)], sha256=digest((root / path).read_bytes())))
        pairs.append(dict(id=pair_id, seed=case_seed, skill=skill, rule=rule, edit=edit, cases=cases))
    write_json(root / "manifest.json", dict(version=1, seed=seed, pairs=pairs))


def validate(root):
    manifest = json.loads((root / "manifest.json").read_bytes())
    ids = set()
    if manifest["version"] != 1 or not manifest["pairs"]:
        raise ValueError("Unsupported or empty manifest")
    for offset, pair in enumerate(manifest["pairs"]):
        seed = manifest["seed"] + offset
        skill = SKILLS[offset % len(SKILLS)]
        rule, edit, scenes = make_pair(seed, skill)
        if (pair["id"], pair["seed"], pair["skill"], pair["rule"], pair["edit"]) != (
                f"p{seed}", seed, skill, rule, edit):
            raise ValueError(f"Unexpected pair metadata: {pair['id']}")
        first, second = pair["cases"]
        if (first["question"] != second["question"] or first["accepted"] == second["accepted"]
                or swapped(first["scene"], edit) != second["scene"]):
            raise ValueError(f"Question, answer flip, or swap failed: {pair['id']}")
        for variant, (case, scene) in enumerate(zip(pair["cases"], scenes)):
            expected_id = digest(f"ShelfCheck/v1/{seed}/{variant}".encode())[:20]
            if case["id"] != expected_id or case["id"] in ids or case["image"] != f"images/{expected_id}.png":
                raise ValueError("Duplicate case ID or unexpected path")
            ids.add(case["id"])
            if (case["scene"], case["question"], case["accepted"]) != (
                    scene, question(rule), [answer(scene, rule)]):
                raise ValueError(f"Ground truth mismatch: {case['id']}")
            path = root / case["image"]
            if digest(path.read_bytes()) != case["sha256"]:
                raise ValueError(f"Image hash mismatch: {case['id']}")
            with Image.open(path) as image:
                if image.format != "PNG" or image.size != SIZE or image.tobytes() != render(scene).tobytes():
                    raise ValueError(f"Rendered scene mismatch: {case['id']}")
    return manifest

