# Multi-Agent Stock Analyst

A LangGraph system that analyses a US stock and returns a cited Buy, Hold or Sell
recommendation. **Educational project, not financial advice.**

Status: phases 1 (foundations), 2 (scoring) and 3 (RAG) built; phase 4 (agents) in progress. See [SPEC.md](SPEC.md) for the design.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com/).

```shell
uv sync                # create .venv with the exact versions in uv.lock
cp .env.example .env   # then fill in your keys
uv run pytest
```

Models are chosen in `config.yaml`. To move one role to another model, add it under
`models.roles`, for example `judge: hosted`.

| Profile | Runs on | Needs |
|---|---|---|
| `local` (default) | Your GPU, through Ollama | Nothing else; free |
| `claude_code` | Claude, through your own Claude Code login | The endpoint below; uses your plan's allowance |
| `hosted` | Claude API | `ANTHROPIC_API_KEY`, billed per use |

To let Claude write the filing answers, start the endpoint and leave it running:

```shell
uv run python -m stock_agents.claude_code_api
```

Then, in another terminal, choose it for one question, or set `qa_agent: claude_code` under
`models.roles` to make it permanent:

```shell
uv run python -m stock_agents.rag.cite NVDA "Why did gross margin fall?" --answer-profile claude_code
```

The endpoint accepts requests from this computer only, and does not support tool calls. It is for
your own use: Anthropic does not allow a personal plan to serve other people's requests, so a shared
dashboard must use `local` or `hosted`.

## Data

Every provider takes an `as_of` date and returns only what was public by the end of that day.

| Data | Source | How later information is kept out |
|---|---|---|
| Prices | yfinance | Yahoo's split adjustment is undone; prices are adjusted only for events up to `as_of` |
| Financials | SEC EDGAR | Only facts filed by `as_of`, so later restatements are invisible |
| Filings | SEC EDGAR | Only filings submitted by `as_of` |
| News | Alpaca | Only articles published, and last edited, by `as_of` |

Prices, financials, filings and the search index are cached in `.cache/`, which is safe to delete. News is kept in
`data/news/`. Do not delete it, because old articles may no longer be available.

## Scores

```shell
uv run python -m stock_agents.scores                          # all 10 demo stocks, today
uv run python -m stock_agents.scores AAPL --as-of 2024-06-28  # one stock on a past date
```

Technical and financial scores run from -1 to 1 and are calculated entirely in Python. A metric
that cannot be calculated lowers the confidence instead of being guessed. Thresholds are in
`config.yaml`.

## Analysis

```shell
uv run python -m stock_agents.analyse NVDA --as-of 2026-12-22   # needs Ollama running
```

Three analysts run as parallel LangGraph branches: technical, financial (with filing search) and
sentiment. Code sets every score. The LLM labels the news and explains the evidence, and code
rejects an explanation that cites unknown evidence or contains a number its evidence does not.

- Filing questions search the newest quarter's filings first, and older ones only if those give no
  answer. Code adds the period to every filing claim.
- An analyst without a valid score is shown as failed with the reason, and the others continue. If only
  its explanation fails the checks, the score is kept and the report says that the text is missing.
  The same applies if the model gives no valid answer to a filing question.
  With fewer than two usable scores the result is `INSUFFICIENT_DATA`.
- Every step is saved in `.cache/checkpoints.sqlite`. Run the same command again to finish a run that
  was stopped, or to see a finished one. `--new` discards the saved result.
  Changing a model in `config.yaml` starts a new run.
- `--profile claude_code` uses Claude for every agent (see Setup) and more of your plan's allowance.

After the analysts:

- **Bull and bear** each argue from the collected evidence, with the same checks on IDs and numbers.
- **The judge** weighs both sides and writes a comment. It was built to adjust the score by up to 0.15,
  but it failed its test (see Judge below), so its adjustment is 0. `judge_moves_score` in
  `config.yaml` turns it on for experiments.
- **Code** sets the final score and the recommendation: BUY from 0.25, SELL from -0.25, else HOLD.
- **Risk warnings** cover high volatility, weak or missing analysts, and an earnings release expected
  within 14 days. They never change the score. The earnings date is an estimate: a release from about
  a year ago plus 52 weeks. Over two years of the 10 demo stocks, the warning was on a week before all
  80 releases. About 1 in 9 warning days had no release in the next 14 days.

The result is a Markdown report that names the model behind it. The LLM writes only a short overview, checked like the other texts.
Code writes the scores, tables, warnings and source links, so a model cannot mistype them. With too
little data, code writes the whole report. To save it, add `> report.md` to the command.

## Filing search

```shell
uv run python -m stock_agents.rag.ingest        # index all 10 demo stocks
uv run python -m stock_agents.rag.ingest AAPL   # index one stock
```

This indexes the latest 10-K, three 10-Qs and four earnings releases. Reports are cut down to
Business, Risk Factors and MD&A, then split into chunks of at most 450 tokens. The embedding model
runs on the CPU and is downloaded on first use. Filings already indexed are skipped.

```shell
uv run python -m stock_agents.rag.retrieve AAPL "Why did gross margin change?" --as-of 2026-08-15
```

This runs a vector search and a BM25 keyword search over the filings public on that date, merges them
with reciprocal rank fusion, reranks the top 20 and prints the best 5. `--method vector` or
`--method hybrid` leaves out the later stages for comparison.

```shell
uv run python -m stock_agents.rag.cite AAPL "Why did gross margin change?"   # needs Ollama running
```

This also asks the local model which passages are relevant, rewrites the search at most twice if none
are, and writes a short cited answer. Code rejects any claim that cites a passage that was not
retrieved. That proves the source exists, not that it supports the claim.

## Filing search test

30 questions on the 10 demo stocks, 5 of which the filings cannot answer, and 10 fresh questions
(2 unanswerable) that were held back until every search setting was chosen. Run them with
`uv run python -m evals.rag` and `uv run python -m evals.rag --questions rag_questions_3`.

| In the 5 passages kept | Vector | Hybrid | Hybrid + reranking |
|---|---|---|---|
| Correct section, original (target 80%) | 100% | 100% | 100% |
| Passage that states the answer, original (25) | 76% | 80% | 88% |
| Passage that states the answer, fresh (8) | 5 of 8 | 5 of 8 | 7 of 8 |
| Median seconds per search | 0.07 | 0.13 | 1.1 |

The answers were then made shorter: at most 3 claims, with the direct answer first. A claim is also
rejected if a number in it is not in a passage it cites. A third set of 10 questions
(`rag_questions_4`), written before that change, compares both versions.

| Answers from `qwen3.5:9b`, hybrid + reranking | Up to 4 claims | Up to 3, direct answer first |
|---|---|---|
| Main point correct, original (25) | 21 | 20 |
| Main point correct, first fresh set (8) | 5 | 6 |
| Main point correct, new fresh set (8) | 7 | 7 |
| Declined when unanswerable (9; target 80%) | 9 | 9 |
| Claims written | 153 | 75 |
| Claims with a clear mistake | about 8 (5%) | 9 (12%) |
| Median seconds per answer, by set | 12 to 14 | 7 to 9 |

Main points and mistakes are a first reading by Claude, not yet confirmed by hand.

- The section target is easy: five random passages would include a correct section 83% of the time.
- Every passage starts with a line naming the company, document, section and period. Without it,
  the setup in use found a passage that states the answer for 72% of the original questions.
- The original questions were used to choose the settings, so the fresh ones are the fairer test.
  With only 8 of them, one question is 12 points.
- The two wrongly declined questions lacked a passage stating the answer. The search missed it.
- Shorter answers are faster and quicker to check, but not more accurate. What went were mostly
  correct extra claims, so the mistakes are a larger share of what is left.
- The number check rejected nothing in the last run. On the earlier claims it caught two numbers
  the model had calculated, one of them wrong. It cannot catch a real number used wrongly.
- Answers can contain wrong details. One gave Alphabet's free cash flow of -$5,855 million as
  positive, and one turned a $37 million gain into a loss. Figures in the final report therefore come from code, not from these answers.
- The cited passages support 66 of 75 claims (88%), which misses the 90% target. Claude marked the
  claims; the project owner agreed with the 9 marked unsupported.

### Would a stronger model fix the answers?

The same 50 questions, prompt and local search, with only the answer step changed:

| Answer model | `qwen3.5:9b` (used by the app) | Claude Opus 5.6 |
|---|---|---|
| Claims supported by their passages (target 90%) | 66 of 75 (88%) | 66 of 66 (100%) |
| Main point correct | 33 of 41 | 36 of 41 |
| Declined when unanswerable | 9 of 9 | 9 of 9 |

- The remaining 5 wrong main points come from search or grading: the answer step never saw the
  passage. It declined three and gave a correct but less direct figure for two.
- Claude marked both sets of claims, including its own answers, so 100% needs an independent check.
- Claude ran through the local Claude Code endpoint described under Setup. The app still uses the
  local model by default, and missing the target by 2 points is accepted as a known limitation.

## Model test

20 fixed prompts per model on an RTX 4060 Ti (8 GB), with an 8192-token context. Run it with
`uv run python -m evals.structured_output local`.

| Model | Valid first try | Valid after retry | Median seconds | On GPU |
|---|---|---|---|---|
| `qwen3.5:9b` (default) | 100% | 100% | 1.9 | 87% |
| `qwen3.5:4b` (fallback) | 100% | 100% | 1.0 | 100% |
| `granite4.2:8b` | 100% | 100% | 1.7 | 91% |
| `deepseek-r1:8b` | 95% | 100% | 8.2 | 100% |

### News sentiment

100 headlines labelled by hand by the project owner, 10 per stock, from dates not used while writing
the prompt. Run it with `uv run python -m evals.news_sentiment local`.

| Labels from `qwen3.5:9b` | Agreement (target 80%) | Positive (22) | Neutral (68) | Negative (10) |
|---|---|---|---|---|
| First prompt | 41% | 20 | 12 | 9 |
| Second prompt | 75% | 13 | 53 | 9 |

- The second prompt misses the target. Always answering "neutral" would agree 68% of the time.
- It leans negative: the average label is -0.02, against +0.12 by hand.
- On the 62 articles it rates relevant, which drive the score, agreement is 65%.
- The hand labels followed the same definitions as the second prompt, which favours it over the first.

The prompt was then revised with rules for ratings, price targets, forecasts and deals. It reaches 80%
on the headlines above, but they were used to write those rules, so 50 new headlines tested it. Run
this with `uv run python -m evals.news_sentiment local headlines_2`.

| Labels on the 50 new headlines | Agreement (target 80%) | Positive (8) | Neutral (35) | Negative (7) |
|---|---|---|---|---|
| `qwen3.5:9b`, revised prompt (used by the app) | 60% | 5 | 20 | 5 |
| Claude Opus 5.6, revised prompt | 72% | 6 | 25 | 5 |
| Always "neutral" | 70% | 0 | 35 | 0 |

- Both miss the target. The second prompt gets 58% here with the local model, so the added rules made
  almost no difference on new headlines.
- On the articles each model rates relevant, agreement is 13 of 29 for the local model and 11 of 19
  for Claude.
- The hand labels are not fully consistent. Three price target changes and two insider sales were
  labelled differently from similar headlines in the first set. The labels were not changed after the
  test. Following the first set would give 70% and 82%, but this was worked out after seeing the
  results, so it does not count as a pass.
- The local model stays the default, and the miss is accepted as a known limitation. Sentiment has the
  lowest weight of the three analysts.

### Judge

10 fixed cases with invented companies, 5 runs each, with the evidence in a different order each time.
In 6 cases the filings add something the base score misses, such as a one-time gain. In 4 they do not,
and the judge should leave the score alone. Run it with `uv run python -m evals.judge local`.

| Judge | Stable cases (target 10) | Right when filings matter (target 80%) | Leaves the score alone (target 80%) |
|---|---|---|---|
| `qwen3.5:9b` | 9 | 97% | 25% |
| `qwen3.5:9b`, bull and bear by Claude | 10 | 97% | 40% |
| Claude Opus 5.6 | 10 | 100% | 80% |

- The local judge finds real one-time effects, but nearly always adjusts something. Often it repeats
  what the score already counts, which can move a stock from SELL to HOLD.
- Claude passes here, but on real data (22 December 2026) it also moved CAT from SELL to HOLD because
  of revenue growth already in the score. So neither model may change the score. The backtest will
  show whether a judge adds anything.
- Claude wrote the cases, which may favour Claude. The two 80% targets were set before the first run.

### Explanations

20 reports from `qwen3.5:9b`, for the 10 demo stocks on two dates not used while writing the prompts.
Every AI sentence was compared with the evidence it cites. Prepare the review file with
`uv run python -m evals.explanations local`; the marked one is in `evals/results/`.

| 444 AI sentences | Count | Target |
|---|---|---|
| Wrong number or direction | 15 (3%), in 8 of 20 reports | 0 |
| Other mistake, such as a wrong period or an unsupported cause | 42 (9%) | None set |

- The target is missed. No mistake changes a score or recommendation, because code sets those.
- Claude Opus did all the marking, including the second look below. The spec asks for a check by hand,
  which has not been done, so these counts are an estimate.
- The first pass was too mild. A second look at 50 random sentences it had not flagged found no wrong
  number or direction, but 8 other mistakes (16%). The real share of other mistakes is therefore
  probably nearer 20% than 9%.
- In 8 of the 15, an amount of change is given as a total: spending that rose by $2.8 billion became
  spending of $2.8 billion. The number check cannot see this, because the number is real.
- Ten of the 42 said "the past five months" for a period that had ended a month earlier. The evidence
  now names both dates. In five new reports, all 7 sentences about that price change then gave the
  right period. The table was made before the change and has not been repeated.
- Other common mistakes are calling an effect "one-time" or "lasting" when the filing does not, and
  joining two unrelated facts as cause and effect.

### Final run

All 10 demo stocks as of 31 December 2026 with `qwen3.5:9b`, at 1 to 3 minutes each: AAPL, MSFT, AMZN
and XOM were BUY, and NVDA, GOOGL, WMT, KO, JNJ and CAT were HOLD. In every report, all cited evidence
exists and every filing and news item has a link.

- **Forced failure:** with the news made unavailable, NVDA's report shows the sentiment analyst as
  failed with the reason, warns that it is not in the score, and contains no news.
- **Real failure:** Yahoo returned no prices for WMT in three tries. Two analysts failed, so the
  result was `INSUFFICIENT_DATA`. Running it again with `--new` a few minutes later gave HOLD.
- **Missing text:** the bull gave no valid answer for JNJ, so that report has no debate and says why.

## Known limitations

- A failed analyst can change the recommendation. Without its negative news, NVDA went from HOLD
  (+0.15) to BUY (+0.28). Check the warnings before trusting a report with a failed analyst.
- A report with a failed analyst is saved like any other, so the same command shows it again. Use
  `--new` to retry.
- With the local model, 88% of the claims in filing answers are supported by their passages, below
  the 90% target. It sometimes mixes up periods or misreads a gain as a loss.
- AI-written explanations contain mistakes that the checks in code cannot see: in 20 reports, Claude
  found a wrong number or direction in 3% of the sentences. Trust the scores and the evidence list
  over the text.
- The news labels are weak evidence. On 50 new headlines the local model agrees with the hand labels
  on 60%, below the 80% target and below always answering "neutral" (70%).
- News history starts on 29 April 2026, so sentiment cannot be tested on earlier dates.
- NVDA has no free cash flow yield before November 2024: the SEC data lacks some of its
  capital spending figures.
- CAT's total debt is available once a year and includes its lending business. In other quarters
  its debt/equity is missing, which may flatter its score.
- Debt excludes most lease obligations, so debt/equity can be lower than on sites such as Yahoo.
- A trading day that Yahoo skips is filled in only when the price cache next refreshes.
