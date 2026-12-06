# 90-second demo

Open [the seed 42 pair](demo/opening/browse/index.html) with references hidden. Keep a terminal open at the project root.

| Time | Screen and narration |
| --- | --- |
| 0–15 s | Show both shelf images and read the shared prompt. “On the bottom shelf, is NORVI to the left of VELTO? Reply with YES or NO only.” Give viewers a moment to look at both. |
| 15–32 s | Point to the first two packages on the bottom shelf. “On the left image, VELTO is first. On the right, NORVI is first. Only those two packages swapped.” Click **Reveal reference answers**. “Left is NO. Right is YES.” |
| 32–49 s | Run the command below. “Seed 43 generates a fresh pair with a different question and verifies that its answer flips.” Open the generated gallery if time permits. |
| 49–68 s | Show the two terminal grades. “The same plausible NO is correct on the first image. On the second, the reference is YES. NO scores wrong and the pair earns zero.” |
| 68–90 s | “Across 60 held-out pairs, the constant-answer baseline got 60 of 120 images right and zero complete pairs. That is a baseline measurement. Live model results are pending. These clean renders isolate package order, while real aisle photos add glare, occlusion, and camera angle.” |

```powershell
python -m shelfcheck_cli demo --seed 43 --out demo/live-43
```
