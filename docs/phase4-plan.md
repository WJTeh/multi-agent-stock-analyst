# Phase 4 plan: multi-agent graph

**Status (2026-12-26):** draft. Phase 3 is confirmed done. No phase 4 code exists yet. Do not start until the project owner has answered the questions under "Please decide" and said to start.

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
- **Sentiment:** 100 headlines, at least 80% agreement with your labels.
- **Explanations:** 20 reports with no wrong numbers or directions.
- **Judge:** 10 fixed cases, 5 runs each, varying by at most 0.05. If it still fails after a simpler prompt, its adjustment becomes 0.
- **Final run:** all 10 demo stocks, plus one forced analyst failure. Then update the README.

## Files
- New: `agents/`, `graph.py`, `analyse.py`, `analysis/sentiment.py`, `analysis/risk.py`, `evals/` tests and unit tests using a fake LLM and no network.
- Changed: `schemas.py`, `analysis/scoring.py`, `config.py`, `config.yaml`, `pyproject.toml`.

## Please decide
1. **New dependency:** `langgraph-checkpoint-sqlite`, needed for the SQLite checkpoints in the spec. OK to add?
2. **Earnings date:** we have no calendar source. I suggest estimating it from past earnings releases and labelling it "estimated".
3. **Your time:** the tests need you to label 100 headlines and check 20 reports. I shouldn't label them, because that would be AI marking AI.
4. **Model:** `local` stays the default. I suggest an `--profile claude_code` option for the whole analysis, since no phase 4 agent needs tools. It would use much more of your Pro allowance than single questions.

## Settled earlier
- 88% claim support from the local model (target 90%) is accepted as a known limitation. See the README.
- No paid API use. Claude is available through the `claude_code` profile, for personal use on one computer only. It cannot make tool calls and must not serve a shared dashboard.
- The marked files in `evals/results/` are the record of the claim check. Rerunning the evaluation with the same settings overwrites them.

## Working on a computer without a GPU
- Steps 1 and 2 can be done there. Run the step 3 tests of the local model on the PC with the GPU.
- Copy `.env` and `data/news/` by hand, because Git ignores them. Old news may not be downloadable again. Copying `.cache/` is optional and saves rebuilding the search index.
- For real AI calls, start `python -m stock_agents.claude_code_api` and set `models.default` to `claude_code` in `config.yaml`. Do not commit that setting.
- Work on one computer at a time: push when finished, pull when switching. Copy newly collected news back too.
