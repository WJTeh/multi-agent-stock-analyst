# Phase 4 plan: multi-agent graph

**Status (2027-01-03):** steps 1 to 3 are done. The tool-call test moved to phase 5. The news labels, the judge and the explanations missed their targets: see the README.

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
**Approved (2026-12-30).** Built in two parts, with a stop for review after each.

```text
combine_scores -> bull -> bear -> judge -> risk_check -> report_writer
        \-- too little data ------------------------------/
```

### Part 2a: bull, bear, judge and risk checks
- **Bull and bear:** up to 4 cited points each, using only the collected evidence. They reuse step 1's checks: every ID must exist, and every number must be in the evidence it cites. The bear also sees the bull's case. A case must cite at least one item that supports its side, if there is any. A side with no supporting evidence may say that it has no case.
- **Judge:** sees the evidence, both cases and the base score. It returns a reason and evidence IDs first, then a direction (higher, lower or none) and a size. Code sets the sign. It may not cite news, because the base score already counts it. If it cites no filing item (C), code sets the adjustment to 0, because everything else is already in the score. The base score already counts the metrics, so it may adjust only for something the score misses, such as the cause of a change or a conflict between analysts.
- **Limits in code:** a larger adjustment is cut to ±0.15. Unknown IDs or wrong numbers get one retry, then the adjustment is 0. Code then sets the final score and the recommendation.
- **Failures:** if the bull, bear or judge gives no valid answer, the adjustment is 0, the base score stands and the report says why. If the bull or bear fails, the judge is not asked, because it would hear only one side.
- **Risk checks:** warnings only. They never change the score.
  - Volatility: the last 60 trading days, as a yearly figure, is above 40%. On 29 December this flags NVDA (90%), CAT (51%) and GOOGL (43%).
  - Coverage: an analyst failed, has no usable score, or has a confidence below 0.5.
  - Earnings: an estimated release date is at most 14 days away. The estimate is a release from the past year plus 364 days, always labelled "estimated". If the dates cannot be loaded, the report says so.

### Part 2b: report writer
- **LLM:** writes only a short overview of 3 to 5 cited points, with the same ID and number checks.
- **Code:** writes everything else in Markdown: recommendation, base score, adjustment, final score, analyst table, both cases, the judge's reason, risk warnings, missing data, numbered evidence with links, and the disclaimer.
- **Too little data:** code alone writes the report, showing what is available and what failed.
- **Overview fails:** the report is still printed, and says that the overview is missing.
- **Old results:** a saved run from step 1 has no report, so it is run again instead of being shown as finished.

### Files
- New: `agents/debate.py`, `agents/report.py`, `analysis/risk.py`, `tests/graph_fixtures.py`, `tests/test_debate.py`, `tests/test_risk.py`, `tests/test_report.py`.
- Changed: `schemas.py`, `graph.py`, `analyse.py`, `agents/explain.py` (share its checks), `agents/services.py` (earnings dates), `analysis/scoring.py` (final score), `config.py`, `config.yaml`, `tests/test_graph.py`, `README.md`, `SPEC.md`.
- No new dependencies.

### Tests
- An adjustment of 0.3 becomes 0.15. Invalid citations give 0. A final score of exactly 0.25 is BUY and -0.25 is SELL.
- Each failure above, with a fake model. Too little data never calls the debate models.
- A release or price after `as_of` never affects a risk warning.
- A stopped run resumes at the debate without repeating the analysts.
- Then one real run on NVDA with the local model, checking that prompts stay under 6000 tokens.

### Why this design
- **The debate cannot move the result far.** The LLM's effect is at most ±0.15 and is always shown next to the base score.
- **Code writes the report around the LLM's text,** so a score or link cannot be mistyped by a model.
- **Earnings estimate:** companies report in the same week each year. Over 80 past releases of the demo stocks, the release four earlier plus 364 days was within 7 days 75 times. The 5 large misses were for CAT and JNJ, probably because of extra releases in between, so the check uses dates instead of counting releases. Tested on every day of two years, the warning was on a week before all 80 releases, and 11% of warning days were false.
- **Known weakness:** the bear answers second and sees the bull's case, which may favour it. The judge test in step 3 measures stability, not this bias.

### Judge test (2026-12-30, local model, one run each)
- **Problem:** the first judge gave the number before the reason. On 5 stocks and 3 debate orders, 14 of 15 adjustments were negative, some against their own reason. The order of the debate was not the main cause.
- **Change:** reason first, direction and size after, and no news in the reason.
- **On 5 stocks not used to find the problem** (MSFT, GOOGL, AMZN, JNJ, XOM): the old judge's number contradicted its reason on 3 of 5, the new one on none. The old judge lowered all 5; the new one raised 3 and lowered 2.
- **Still open:** on all 10 stocks the judge never chose "none", and it sometimes counts price signals again. It moved CAT from SELL to HOLD using only signals already in the score.

- **Bear case, fixed 2026-12-31:** for AMZN the bear had only repeated the bull's points. On all 10 stocks both sides now argue their own case on the first try. For XOM, where no item is negative, the bear says it has no case.

- **Filing and period rules (2026-12-31):** code rejects "last quarter" and similar phrases that the evidence does not use. The rerun had none, and AMZN's gain is now dated correctly.
- **The filing rule did not fix CAT.** The judge now cites a filing that only repeats the revenue growth, and still moves SELL to HOLD (-0.28 to -0.23).
- **The judge is unstable.** After small prompt changes, JNJ went from +0.05 to -0.08 on the same evidence. XOM is the first stock where it chose "none".
- **Judge test, done early:** the local model failed and Claude passed on the fixed cases, but on real stocks Claude also moved CAT to HOLD. See the README. **Decided 2026-12-31:** the adjustment is 0 for every model (`judge_moves_score: false`) and the judge only comments.
- **Direction errors pass the checks.** The MSFT bear said that a price of 458.91 is above an average of 498.11, and the CAT overview that a P/E of 1.28 times its median is below it. Code now states both comparisons in the evidence. Other wrong comparisons are still possible.
- **Decided 2026-12-31:** if only an analyst's explanation fails its checks, its score and evidence are kept and the report says that the text is missing. Before, one wrong date removed XOM's whole sentiment score.

### Decided (2026-12-30): all three as recommended
1. **Spec change:** add `judge_reason: str` to the state, because the spec stores the adjustment but not the reason for it. Recommended: yes.
2. **Risk thresholds:** 40% volatility, 14 days before earnings and 0.5 confidence, all in `config.yaml`. The spec gives no values. Recommended: use these as starting points.
3. **Saved reports:** keep them in the checkpoint database and print them, without a separate file. Recommended: yes, as the simplest option.

## Step 3: model tests
- **Sentiment:** done early, in step 1. It missed the 80% target, which is accepted.
- **Explanations:** done (2027-01-02), and missed: 15 of 444 sentences have a wrong number or direction, against a target of 0. See the README. The evidence for the five-month price change now names its two dates.
- **Judge:** done early, in step 2. It failed, so its adjustment is 0.
- **Final run:** done (2027-01-03), with one forced failure and one real one. See the README.

## Next session
Idea from the project owner: one app with two uses. The local model is for interview demos, and `--profile claude_code` is for their own stock research. Both already work through the same switch.

All five steps are done. Decided 2027-01-03: the tool-call test from section 7 of the spec moves to phase 5, because it needs the Q&A agent.
1. Done (2027-01-01): show the model's name in each report.
2. Done (2027-01-02): if the model gives two invalid answers in the filing search, only that question is lost. The financial score and the other answers are kept, and the report has a note.
3. Done (2027-01-02): NVDA for 2026-12-22 on both models, one run each, first compared by Claude.
   - Both give HOLD: -0.01 on Claude, -0.02 on the local model. Only the news labels differ: 2 positive, 6 neutral and 18 negative on Claude, against 5, 3 and 24.
   - The local model gives a cause of Graphics revenue (9% of the total) as a cause of total revenue, and twice says "over the past five months" for a period that ended a month earlier. Both passed the checks.
   - Claude's judge noticed that a $4.5 billion charge a year earlier flatters the margin increase. The local judge only repeated what the score counts.
4. Done (2027-01-02): 20 local reports on 2026-08-28 and 2026-11-20, marked by Claude Opus, not by hand, in `evals/results/explanations_local.md`.
5. Done (2027-01-03): final run on all 10 demo stocks, and the README is updated.

Known and not fixed: a wrong date passes the check if another item cited in the same point has that date (XOM bull case, Mizuho upgrade).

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
