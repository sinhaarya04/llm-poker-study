# llm-poker-study

**Prompted to Play: instructed vs. uninstructed LLM-written poker agents.** A small study run for E[X]
Showdown, Northeastern's bot-poker competition: three models (Claude Opus 5.5 via Claude Code, GPT via the
Codex CLI, DeepSeek via its API) each wrote six-max No-Limit Hold'em bots, once with no strategy guidance and
once for each of ten strategy prompts. The 33 generated bots, two anonymised student bots and four engine
reference bots then played 500 seeded 400-hand matches (186,670 hands).

Headline results (full write-up in [`paper/llm_poker_study.pdf`](paper/llm_poker_study.pdf)):

- The model mattered more than the instructions: Claude and GPT bots won on average (+10.1 and +7.8 bb/100),
  DeepSeek bots lost (-11.6 bb/100).
- Instructions helped Claude (8 of 10 instructed bots beat its free-play bot), were neutral for GPT (4 of 10)
  and hurt DeepSeek (1 of 10).
- Two DeepSeek bots passed every validator check but almost never played a hand. One called a non-existent
  `eval7.Hand` and a blanket `try/except` turned every decision into a fold.

## What is in this repo

```
prompts/                  RTCC strategy prompts (Role, Task, Context, Constraints) + shared context and output blocks
generate.py               builds each prompt and asks each model's CLI/API for a bot, then runs the engine's validator
bots/<model>/<prompt>/    the generated bots exactly as returned: bot.py, raw.txt (full reply), prompt.txt, meta.json
tournament.py             plays the tournament (results/matches.jsonl) and computes per-bot stats (results/summary.json)
analyze.py                turns summary.json + bot metadata into results/analysis.json
results/                  match records, per-bot summary, analysis tables, premium-hand probe (nuts_probe.json)
paper/                    LaTeX source, make_tables.py (renders tables.tex from results/), compiled PDF
```

`results/matches.jsonl` holds the 500 matches used in the paper (matches 0-499 of the pre-drawn schedule).
`results/matches_raw_all.jsonl` is every match that finished before the run was stopped, in completion order.

## Not included

- **Student bots.** The two Showdown submissions (Student A and B) are other people's code and are not in this
  repo. `tournament.py` loads any bots it finds in `bots/student/<id>/bot.py`; without them the pool has 37
  agents instead of 39, so a re-run will not reproduce the paper's tournament exactly. The paper, the tables and
  `analyze.py` only need the committed `results/`, which keep the student bots' anonymised scores.
- **The engine.** Matches run on [fullhouse-engine](https://github.com/uzlez/fullhouse-engine) (MIT), which also
  provides the validator and the four reference bots. The study used a local checkout at commit `f28b0d9`, which
  has a few small engine/sandbox changes not on that repo's public `main` (`a80b269`).

## Running it

Python 3.10+. Clone the engine next to this repo, since the scripts look for `../fullhouse-engine`:

```bash
git clone https://github.com/uzlez/fullhouse-engine.git ../fullhouse-engine
# engine dependencies: see ../fullhouse-engine/requirements.txt (eval7, treys, numpy, scipy, scikit-learn);
# eval7 needs Cython<3 and --no-build-isolation, or use the engine's `make install`
```

Re-run the analysis and paper from the committed results (no engine and no student bots needed; this
reproduces `results/analysis.json` and `paper/tables.tex` exactly):

```bash
python analyze.py                 # results/summary.json -> results/analysis.json
python paper/make_tables.py       # -> paper/tables.tex
cd paper && tectonic llm_poker_study.tex    # or pdflatex
```

Re-play the tournament (engine required). `tournament.py` resumes from `results/matches.jsonl`, so point it at
an empty results folder to start over:

```bash
python tournament.py --results /tmp/poker-run --matches 500 --hands 400 --workers 4
python tournament.py --results /tmp/poker-run --report      # -> /tmp/poker-run/summary.json
```

Regenerate bots. `generate.py` skips any `(model, prompt)` that already has a `meta.json`, so delete a bot's
folder to regenerate it:

```bash
python generate.py --models claude codex deepseek --jobs 3
```

| Model | Needs |
|---|---|
| `claude` | `claude` CLI on PATH, logged in |
| `codex` | Codex CLI at the path in `generate.py` (`CODEX`, the copy bundled with the ChatGPT desktop app on macOS) |
| `deepseek` | `DEEPSEEK_API_KEY` in the environment (see `.env.example`) |
| `gemini` | `gemini` CLI on PATH (this arm was dropped in the study) |

## Environment variables

| Variable | Used by |
|---|---|
| `DEEPSEEK_API_KEY` | `generate.py --models deepseek` only |
