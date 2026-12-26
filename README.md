# Multi-Agent Stock Analyst

A LangGraph system that analyses a US stock and returns a cited Buy, Hold or Sell
recommendation. **Educational project, not financial advice.**

Status: phases 1 (foundations) and 2 (scoring) built; phase 3 (RAG) in progress. See [SPEC.md](SPEC.md) for the design.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com/).

```shell
uv sync                # create .venv with the exact versions in uv.lock
cp .env.example .env   # then fill in your keys
uv run pytest
```

Models are chosen in `config.yaml`. To move one role to another model, add it under
`models.roles`, for example `judge: hosted`.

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
- The cited passages support 66 of 75 claims (88%; target 90%). Claude marked these; the project
  owner has not confirmed them yet.

## Model test

20 fixed prompts per model on an RTX 4060 Ti (8 GB), with an 8192-token context. Run it with
`uv run python -m evals.structured_output local`.

| Model | Valid first try | Valid after retry | Median seconds | On GPU |
|---|---|---|---|---|
| `qwen3.5:9b` (default) | 100% | 100% | 1.9 | 87% |
| `qwen3.5:4b` (fallback) | 100% | 100% | 1.0 | 100% |
| `granite4.2:8b` | 100% | 100% | 1.7 | 91% |
| `deepseek-r1:8b` | 95% | 100% | 8.2 | 100% |

## Known limitations

- News history starts on 29 April 2026, so sentiment cannot be tested on earlier dates.
- NVDA has no free cash flow yield before November 2024: the SEC data lacks some of its
  capital spending figures.
- CAT's total debt is available once a year and includes its lending business. In other quarters
  its debt/equity is missing, which may flatter its score.
- Debt excludes most lease obligations, so debt/equity can be lower than on sites such as Yahoo.
- A trading day that Yahoo skips is filled in only when the price cache next refreshes.
