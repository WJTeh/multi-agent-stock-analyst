# Phase 4 plan: multi-agent graph

**Status (2026-12-30):** step 1 is done. On 50 new headlines the revised news prompt agrees with the project owner's labels on 60% with the local model and 72% with Claude (target 80%). Both miss, and this is accepted as a known limitation: see the README. The prompt and the default model stay as they are. Next: step 2, when the project owner says so.

**Goal:** `python -m stock_agents.analyse NVDA --as-of DATE` prints a full cited report, and a failed analyst is shown as failed, never guessed.

I'll stop after each step so you can review it and decide whether to commit.

## Step 1: three parallel analysts with checkpoints
- **Schemas:** add `Evidence`, `AnalystReport` and `AnalysisState` from the spec. Every piece of evidence gets an ID that later agents must cite.
- **Technical analyst:** reuse the phase 2 score; the LLM only explains the signals.
- **Financial analyst:** reuse the phase 2 score. Code turns its strongest signals into at most 3 filing questions for the phase 3 search.
- **Sentiment analyst:** remove duplicate stories, let the LLM label articles in small batches, then calculate the score and confidence in code.
- **Combine scores:** weights, exclusions and `INSUFFICIENT_DATA` in pure code, following section 4 of the spec.
- **Graph:** three branches run in parallel. An expected error, such as missing data or invalid output, gives a `failed` report and the others continue. SQLite checkpoints let a stopped run resume.

## Step 2: debate, risk checks and report
- **Bull and bear:** one argument each, using only collected evidence. The bear sees the bull's case, as in the spec's diagram.
- **Judge:** proposes an adjustment and cites evidence IDs. Code limits it to ±0.15 and sets it to 0 if the citations are invalid.
- **Risk checks:** volatility, missing data and a possible upcoming earnings date, all in code.
- **Report writer:** the LLM writes the text; code inserts the scores, recommendation, figures and links. The phase 3 number check covers every LLM text.

## Step 3: model tests
- **Sentiment:** done early, in step 1. It missed the 80% target, which is accepted.
- **Explanations:** 20 reports with no wrong numbers or directions.
- **Judge:** 10 fixed cases, 5 runs each, varying by at most 0.05. If it still fails after a simpler prompt, its adjustment becomes 0.
- **Final run:** all 10 demo stocks, plus one forced analyst failure. Then update the README.

## Files
- New: `agents/`, `graph.py`, `analyse.py`, `analysis/sentiment.py`, `analysis/risk.py`, `evals/` tests and unit tests using a fake LLM and no network.
- Changed: `schemas.py`, `analysis/scoring.py`, `config.py`, `config.yaml`, `pyproject.toml`.

## Decided (2026-12-29)
1. **Dependency:** `langgraph-checkpoint-sqlite` is added.
2. **Earnings date:** estimated from past earnings releases and labelled "estimated".
3. **Manual checks:** the project owner labels 100 headlines and checks 20 reports in step 3.
4. **Model:** `local` is the default. `--profile claude_code` runs the whole analysis on Claude.
5. **Too little data:** an analyst counts only if it has a score and a confidence above zero. A quiet news period therefore does not count as a success.

## Settled earlier
- 88% claim support from the local model (target 90%) is accepted as a known limitation. See the README.
- No paid API use. Claude is available through the `claude_code` profile, for personal use on one computer only. It cannot make tool calls and must not serve a shared dashboard.
- The marked files in `evals/results/` are the record of the claim check. Rerunning the evaluation with the same settings overwrites them.

## Working on a computer without a GPU
- Steps 1 and 2 can be done there. Run the step 3 tests of the local model on the PC with the GPU.
- Copy `.env` and `data/news/` by hand, because Git ignores them. Old news may not be downloadable again. Copying `.cache/` is optional and saves rebuilding the search index.
- For real AI calls, start `python -m stock_agents.claude_code_api` and set `models.default` to `claude_code` in `config.yaml`. Do not commit that setting.
- Work on one computer at a time: push when finished, pull when switching. Copy newly collected news back too.
