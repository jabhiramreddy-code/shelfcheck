# ShelfCheck technical report

A model can mark an audit as compliant without noticing a misplaced product. ShelfCheck tests that behavior by asking the same question independently about two synthetic shelves. A two-package swap flips the reference answer while keeping the shelf framing, question, and other packages fixed.

## Task design and verification

- **Relative position** swaps the two named packages on the queried shelf.
- **Adjacency compliance** swaps one named package with a distractor. The other named package stays fixed. The gap changes between zero and one or more intervening packages.
- **Comparative count** exchanges a target package and a distractor across shelves. The two shelves alternate between one and two target packages.

Python generates the scene and derives references directly from package order, index distance, or counts. Pillow renders the two labeled shelves and eight fictional products. Product text, package silhouettes, dimensions, and outlines provide identification cues. The validator compares the regenerated scene and pixels, checks PNG dimensions and checksums, and enforces text fit, clipping, non-overlap, stable IDs, identical questions, answer flips, and the exact edit. No manual data corrections were made. The visual audit independently inspected six rendered pairs per skill. [Audit observations](audit/observations.md)

The held-out set has 20 pairs per skill, with one of each answer label per pair. Development seeds 1000–1011 are disjoint from held-out seeds 20000–20059. The locked manifest includes PNG hashes and the lock records scoring rules. [Held-out manifest](datasets/heldout/manifest.json) · [Scoring lock](datasets/heldout/lock.json)

## Evaluation

Each model gets 120 image-plus-question and 120 question-only requests in reproducibly shuffled order. Requests have no conversation history. The payload carries question text and, in the image condition, PNG bytes. Reference answers and case metadata stay local. Temperature is zero and the default output cap is 64 tokens. Local Ollama runs can use a different cap, which is recorded in their reports. After trimming whitespace and normalizing case, only exact allowed tokens count. Incorrect, invalid, failed, and missing outputs score zero. Reports count invalid outputs, API failures, and missing cases separately and show valid-answer coverage. Limiting analysis to fully answered pairs is unnecessary because pair coverage is reported alongside accuracy.

### Local evidence

| Condition | Skill | Correct images | Correct pairs | Valid coverage |
| --- | --- | ---: | ---: | ---: |
| Constant baseline | All | 60/120 (50.0%) | 0/60 (0.0%) | 100% |
| Fixture with image condition | All | 103/120 (85.8%) | 43/60 (71.7%) | 100% |
| Fixture with image condition | Relative position | 35/40 (87.5%) | 15/20 (75.0%) | 100% |
| Fixture with image condition | Adjacency | 33/40 (82.5%) | 13/20 (65.0%) | 100% |
| Fixture with image condition | Count | 35/40 (87.5%) | 15/20 (75.0%) | 100% |
| Fixture with question-only condition | All | 60/120 (50.0%) | 0/60 (0.0%) | 100% |

The constant baseline returns YES or TOP as appropriate on both cases. Its 50% per-image accuracy and 0% pair accuracy also hold for each skill. All fixture counts had zero invalid, failed, and missing responses. Fixtures exercise the scorer by deliberately producing known right and wrong outputs. [Fixture report](results/fixture/report.json)

In the adjacency fixture case `8f8049456ee379893626`, VELTO and NORVI have KIRVA between them. The fixture says YES and the scorer marks it wrong. After the swap, those two packages are neighbors and YES is correct. A constant YES policy can therefore pass either half of the audit by itself while failing the pair. [Rendered case](datasets/heldout/images/8f8049456ee379893626.png)

### Local Qwen run on a held-out subset

Using Qwen3-VL 2B through Ollama, we evaluated the first three locked pairs per skill (seeds 20000–20008). All 36 requests completed with zero API failures and a 512-token output cap. With images, Qwen got 15 of 18 cases and six of nine pairs right. It got three of three position pairs, one of three adjacency pairs, and two of three count pairs right. Qwen answered NO on an image where NORVI and VELTO were adjacent and the reference answer was YES. Two other image requests and 16 of 18 question-only requests hit the token cap without a final answer. The nine-pair test supports a specific example of an adjacency error. The organizer-approved full evaluation is pending. [Missed adjacency image](datasets/heldout/images/dd04cb793ac456f0af12.png)

## Scope

The experiment isolates whether a response tracks a specific visual change in this renderer. Front-facing synthetic packages with fixed lighting and spacing do not quantify performance on aisle photos with glare, occlusion, camera tilt, look-alike SKU variants, price tags, or dense displays. The three seeded templates test specific relationships. Real retail deployment also needs planogram matching, product identification and explicit handling of uncertain or obstructed views.

Reused libraries are Pillow for rendering and pytest for validation tests. Manifests, scoring, orchestration, and provider HTTP calls use the Python standard library.
