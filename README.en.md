[中文](README.md) | **English**

# Peppa Parent Kit

> Turn *Peppa Pig* episodes into printable parent–child reading material: **a per-episode content schema + TVMaze plot data + a quality checker + a print renderer**.

This is not "yet another template generator". It solves one specific problem:
**how do you make 400+ days genuinely different from each other, and prove it with a machine?**

---

## Why

The usual approach is: write a template, rotate it by topic. The output looks complete, but open day 30 and day 3 side by side and the questions are nearly identical. Parents and children notice.

This kit does three things instead:

1. **Split one episode into 13 structured fields** (plot / timeline / character emotions / vocabulary / key lines / three-tier questions / activity / tips / quiz …), forcing the model to produce content that interlocks with *this* episode rather than generic filler.
2. **Tag the source of every piece** (TVMaze / TMDB / subtitles / LLM), so gaps are traceable and backfillable.
3. **Ship a checker that turns "repetition" into a detectable failure**, instead of asking a human to read 446 pages.

---

## Layout

```
peppa-parent-kit/
├── schema/
│   └── peppa_daily_content.schema.json   # JSON Schema (draft 2020-12)
├── data/
│   ├── tvmaze_peppa_episodes.json        # TVMaze 9 seasons, 451 episodes (341 with a summary)
│   └── MANIFEST.json                     # dataset scope: counts / gaps / season numbering
├── tools/
│   ├── content_check.py                  # quality checker: schema / counts / interlock / repetition / difficulty
│   ├── render_daily_cards.py             # content JSON → A4 two-column printable HTML(/PDF)
│   └── batch_generate.py                 # batch generation: 30-day anti-repetition + self-check + resume
├── samples/
│   └── content_gold.json                 # gold sample: 3 episodes fully filled
└── docs/
    └── SCHEMA.md                         # field dictionary and authoring guide
```

---

## Quick start

```bash
git clone https://github.com/logic77lhl/peppa-parent-kit.git
cd peppa-parent-kit
pip install -r requirements.txt            # jsonschema + pytest

# validate a content file (exit code 0 = pass)
python tools/content_check.py samples/content_gold.json

# render: defaults to samples/content_gold.html
python tools/render_daily_cards.py
python tools/render_daily_cards.py --input samples/content_gold.json --out my_cards
# add --pdf to render via local Edge (in PATH, or set EDGE_PATH)
python tools/render_daily_cards.py --pdf

# run tests
python -m pytest -q
```

---

## The daily content schema

13 blocks per episode:

| Block | Purpose | Key constraint |
|---|---|---|
| `plot` | Chinese plot + source tag | 30–160 characters, **only what happened** |
| `core` | core lesson + value word + main emotion | `lesson` ≤ 40 characters |
| `concepts` | concept tags | 1–4, each 2–4 characters |
| `beats` | scene timeline | 3–6 beats, each with a stage enum |
| `roles` | characters and their emotional path | e.g. `bored → excited → frustrated → happy` |
| `words` | today's vocabulary | 3–6, each `example` must be a line from this episode |
| `lines` | read-aloud key lines | 1–3, with grammar tags |
| `ask` | three-tier questions | 2–4, must include a recall question and an open one |
| `play` | activity | uses things already at home, with a duration |
| `tips` | parent notes | pronunciation / culture / parenting / safety |
| `quiz` | quick quiz | 2–3 options, records the answer index |
| `review` | spaced review | default `[1,3,7,21]` days |
| `quality` | self-check results | filled in by the checker |

### 11 day types (`day_type`)

```
new episode · dialogue · vocabulary · hands-on · making · family · review · theme week · milestone · twist · screen-free
```

The day type decides the visual emphasis of the card — dialogue days blow up the key line, vocabulary days blow up the word card, hands-on days blow up the activity. Details in [docs/SCHEMA.md](docs/SCHEMA.md).

---

## The quality checker

```bash
$ python tools/content_check.py samples/content_gold.json
=== content_gold.json ===
episodes: 3   errors: 0   warnings: 0
  ✓ all clear
```

Five categories (JSON Schema structural validation first, then these business rules; falls back to built-in checks if jsonschema is absent):

| Category | Checks |
|---|---|
| **Structure** | missing required fields, wrong types, invalid enums, `ep` format, duplicate `day` |
| **Counts** | plot length range, 3–6 beats, 3–6 words, 2–4 questions, quiz option/answer bounds |
| **Interlock** | keyword overlap between questions/activities and this episode's content (with synonyms, e.g. puddle ↔ mud puddle) |
| **Repetition** | within a 30-day sliding window: ≥2 near-duplicate questions, duplicate activities, repeated key lines |
| **Difficulty** | vocabulary level mismatch, missing review on review days |

Measured: the gold sample gets **0 errors, 0 warnings**; older template-generated data got **42 errors, 18 warnings**.

---

## Data sources

| Data | Source | Coverage |
|---|---|---|
| Plot summaries (in-repo data file) | [TVMaze](https://www.tvmaze.com/shows/4972/peppa-pig) public API | 9 seasons, 451 episodes; 341 with a summary, 110 empty |
| Episode list (planning) | Bilibili 12-season verified table (446 episodes) | reference table **not in this repo**; planning only |
| Chinese plot / questions / activities | LLM, grounded on those summaries | repo contains only a 3-episode gold sample |

Exact counts, gaps and season numbering: [data/MANIFEST.json](data/MANIFEST.json).

TVMaze needs no API key. The missing 110 episodes can be backfilled from TMDB or subtitles; `plot.source` already carries the provenance.

### About season numbering (important)

The same episodes ship as different season numbers in different markets (TVMaze/TMDB 9, mainland China 11, Bilibili 12). Do not mix the two scopes:

- **The plot data file** uses TVMaze 9-season numbering (451 episodes) — this is the actual in-repo data.
- **446 episodes / Bilibili 12 seasons** is the planning episode list; the verified table is not yet in the repo.

State which scope a number belongs to before citing it.

---

## Batch generation workflow

`tools/batch_generate.py` automates anti-repetition: for each episode it injects the words / questions / activities / key lines used in the last 30 days into the prompt, self-checks the result with the business rules, retries on errors, and supports resuming.

It uses the OpenAI-compatible service from environment variables (`WB2API_BASE` + `WB2API_KEY`/`WORKBUDDY_API_KEY`):

```bash
# small pilot first
python tools/batch_generate.py --limit 10 --model global:hy4flash

# then run the full batch (--start/--end for range, --out for output)
python tools/batch_generate.py --model global:hy4flash --out data/generated_content.json

# validate the result immediately
python tools/content_check.py data/generated_content.json
```

Notes:

- With **thinking models** (e.g. hy4flash), reasoning eats most of the token budget; the script defaults to `max_tokens=20000` so the JSON body is complete. Raise it if a different model truncates.
- Episodes without an English summary (110 of them) are skipped and reported; backfill from TMDB/subtitles first.
- Content quality (factual accuracy, whether key lines are real quotes) still needs human spot-checking; the machine only guarantees structure / counts / interlock / repetition / difficulty.

---

## Print rendering

`tools/render_daily_cards.py` turns content JSON into an A4 two-column printable HTML (add `--pdf` for PDF via Edge). Defaults to `samples/content_gold.json`; use `--input` / `--out` to override.

Traps already handled in code:

- **Edge prints Letter by default** → `@page { size: A4 portrait }` must be explicit.
- **The complete overflow test**: total pages after printing must equal designed pages; any single overflowing page increases the total.
- **When one column doesn't fit, go two columns** — halving the A4 height works far better than shrinking type.
- Image blocks need `-webkit-print-color-adjust: exact` to survive the PDF.

---

## Tests

```bash
pip install -r requirements.txt
python -m pytest -q        # 9 tests: checker pass/fail + renderer fields/escaping
```

GitHub Actions (`.github/workflows/validate.yml`) runs the checker and tests on every push / PR.

---

## Where the tool stops

This kit **does not generate the teaching content**. It only does structure, layout, and checking.

The quality of the cognitive content (questions, activities, key lines) depends on what you feed the model. The schema turns "quality" into checkable fields and rules — but whoever fills it in (human or model) is still responsible for each episode. That's deliberate: the tool doesn't pretend to replace understanding.

---

## License

MIT.

Episode data is organised from TVMaze (CC BY) and is for personal study and family use. *Peppa Pig* is © Astley Baker Davies / eOne; this repo contains no animation assets.
