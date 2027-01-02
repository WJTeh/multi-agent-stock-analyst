# Multi-Agent Stock Analyst: Project Spec

**Progress (2027-01-03):** phases 1-3 are done. Every item of phase 4 is built and tested, and it waits for the project owner's confirmation. The judge failed its test, so it comments without changing the score. Details: `docs/phase4-plan.md`.

## 1. Goal

A LangGraph system that takes a US stock ticker and returns a Buy, Hold or Sell recommendation, backed by technical, financial and sentiment analysis. Every claim must trace back to a calculated number or a cited source.

This is a portfolio project. It should demonstrate:

- LangGraph: typed state, parallel branches, conditional routing, loops, checkpoints
- RAG: ingestion, hybrid retrieval, reranking, self-correction, citations, evaluation
- LangChain: structured output, swappable models, and a tool-using agent
- Engineering judgement: code calculates, the LLM interprets, and results are tested honestly

**Approach:** the whole system is planned here and built in phases. Each phase ends with something that works. There is no fixed deadline.

### Out of scope
- Real-money trading
- Intraday data, options, crypto, non-US stocks
- Banks and insurers (their statements need different ratios)
- User accounts and cloud deployment

### Assumptions (change if wrong)
- Recommendation horizon: 1-3 months
- Demo stocks: AAPL, MSFT, NVDA, GOOGL, AMZN, WMT, KO, JNJ, CAT, XOM
- All data sources are free

## 2. Core rules

1. **Code calculates, the LLM interprets.** Indicators, ratios, scores and position sizes come from Python. The LLM never does arithmetic.
2. **Everything takes an `as_of` date.** No function may return data that was not public on that date. This makes honest backtesting possible.
3. **Agents return validated Pydantic objects**, not free text.
4. **No evidence, no claim.** Statements from documents need a citation. If retrieval finds nothing, the system says so.
5. **Failures are visible.** A failed analyst is reported as missing, never filled with a guess.
6. **Models are configuration.** No model name appears outside the config file.

## 3. Architecture

```text
                      user input
                          |
                        router
               /                     \
        full analysis          follow-up question
              |                        |
       load market data        Q&A agent (tools + RAG)
              |                        |
     +--------+--------+             answer
     |        |        |
technical financial sentiment      <- parallel branches
     |    (uses RAG)   |
     +--------+--------+
              |
     combine scores (code)
         /          \
  enough data    too little data
       |               |
bull -> bear -> judge  |
       |               |
 risk checks (code)    |
         \          /
        report writer
              |
       saved + displayed
              |
   paper trading bot (separate graph, section 9)
```

The main path is a fixed graph rather than an LLM supervisor. The steps are always the same, so letting an LLM choose them adds cost and failure points. The follow-up Q&A agent is where an agent really does choose its own tools.

Do not use the `langgraph-supervisor` package. LangChain's docs say it is no longer actively maintained.

### Nodes

| Node | Type | Job |
|---|---|---|
| `router` | Code first, LLM fallback | Ticker means full analysis; question means Q&A |
| `load_data` | Code | Fetch and cache prices, financials and news for `as_of` |
| `technical_analyst` | Code + LLM | Calculate signals, then explain them |
| `financial_analyst` | Code + RAG + LLM | Calculate ratios, then find the reasons in filings |
| `sentiment_analyst` | LLM + code | Label each article, then aggregate in code |
| `combine_scores` | Code | Weighted score |
| `bull`, `bear` | LLM | One argument each, using only collected evidence |
| `judge` | LLM | Weigh both sides and make a bounded adjustment |
| `risk_check` | Code | Volatility, data coverage and earnings-date warnings. The next earnings date is estimated from past releases and labelled "estimated" |
| `report_writer` | LLM | Readable report with citations |
| `qa_agent` | LangChain `create_agent` | Answer follow-ups using tools: `search_filings`, `get_metric`, `get_price_history`, `get_news`, `get_past_analysis` |

### State

```python
class AnalystReport(BaseModel):
    analyst: Literal["technical", "financial", "sentiment"]
    status: Literal["ok", "failed"]
    score: float | None  # -1 to 1, set by code
    confidence: float | None  # 0 to 1, set by code
    summary: str  # written by the LLM
    evidence: list[Evidence]  # metric values or document citations
    notes: list[str]  # set by code: why it failed, or what is missing


class AnalysisState(TypedDict):
    ticker: str
    as_of: date
    data_errors: dict[str, str]  # what load_data could not load
    reports: Annotated[list[AnalystReport], operator.add]  # parallel-safe
    base_score: float | None
    bull_case: str
    bear_case: str
    adjustment: float
    judge_reason: str  # for the adjustment, or why there is none
    final_score: float | None
    recommendation: Literal["BUY", "HOLD", "SELL", "INSUFFICIENT_DATA"]
    risk_flags: list[str]
    report_md: str
```

Use the SQLite checkpointer so a run can resume, and so the Q&A agent can see the earlier analysis. Store dataframes in the cache, not in graph state.

## 4. Scoring

The thresholds below are reasonable starting points, not proven values. Keep them in config. Do not tune them on the backtest's final test period.

### Technical (calculated from daily prices)

| Signal | +1 | -1 | Weight |
|---|---|---|---|
| Trend | Close > SMA50 > SMA200 | Close < SMA50 < SMA200 | 0.35 |
| Momentum (6 months, skipping the last month) | Above +10% | Below -10% | 0.25 |
| MACD histogram | Positive | Negative | 0.15 |
| RSI(14) | Below 30 | Above 70 | 0.15 |
| OBV slope (20 days) | Rising | Falling | 0.10 |

OBV slope is the sign of a straight-line fit through the last 20 daily values. Anything else scores 0. The score is the weighted average of the signals that could be calculated. Confidence is the share of total weight that could be calculated.

### Financial (equal weights)

| Metric | +1 | -1 |
|---|---|---|
| Revenue growth, trailing 12 months | Above 10% | Below 0% |
| Net margin change, year on year | Above +1 point | Below -1 point |
| Return on equity | Above 15% | Below 5% |
| Debt / equity | Below 0.5 | Above 2 |
| Free cash flow yield | Above 5% | Below 2% |
| P/E against its own 5-year median | Below 0.85x | Above 1.25x |

Confidence is available metrics divided by six. Mark ROE and debt/equity as unavailable if equity is negative, and P/E as unavailable if earnings are negative.

- Use values from the latest reported quarter. If it has no debt figure, debt/equity is unavailable (CAT reports full debt once a year).
- The 5-year P/E median uses month-end P/Es, each with only the earnings filed by then. It needs at least 36 of the 60 months.

### Sentiment
- Use news from the 14 days before `as_of`.
- The LLM labels each article -1, 0 or 1 and gives a relevance from 0 to 1: how much it matters to the company's value. Routine news is neutral with low relevance.
- Article weight = relevance x 0.5^(age in days / 3).
- Score = weighted average of labels.
- Confidence = min(1, relevant articles / 10), where relevance is at least 0.5.
- Remove duplicate stories before labelling.

### Final recommendation

```text
weights:     financial 0.40, technical 0.35, sentiment 0.25
base_score = sum(weight * confidence * score) / sum(weight * confidence)
final_score = clip(base_score + judge_adjustment, -1, 1)

judge_adjustment is limited to +/-0.15 and must cite evidence
(currently 0: the judge failed its test in section 7, so it only comments)

BUY  if final_score >= 0.25
SELL if final_score <= -0.25
HOLD otherwise
INSUFFICIENT_DATA if fewer than two analysts have a usable score
```

Exclude failed analysts and those with zero confidence; neither has a usable score. Always show both the base score and the adjustment, so the LLM's effect is visible.

## 5. RAG

**Purpose:** explain the numbers. For example, ratios show that margins fell, and filings explain why.

**Documents:** latest 10-K, last three 10-Qs and last four 8-K earnings releases from SEC EDGAR, for all 10 demo stocks. A new ticker is ingested the first time it is analysed. If filings are missing, the report uses ratios only and says so.

### Ingestion
1. Download filings, then parse the HTML into sections (Business, Risk Factors, MD&A).
2. Split by section first, then into chunks of at most 450 tokens with a small overlap. The embedding model and reranker read at most 512 tokens.
3. Keep tables whole where possible. Split a longer table by rows and repeat its header.
4. Start each chunk with a one-line label: company, document, section and period, or the publication date for an earnings release. A chunk on its own rarely says what period it covers.
5. Store metadata: `ticker`, `form`, `section`, `period_end`, `filed_at`, `url`, `chunk_id`.
6. Skip filings that are already indexed.

### Retrieval
1. Filter by ticker and `filed_at <= as_of`.
2. Run vector search and BM25, then merge with reciprocal rank fusion.
3. Rerank the top 20 and keep the top 5, or fewer if they would push the prompt over 6000 tokens.
4. Grade relevance. If the results are weak, rewrite the query and retry, at most twice.
5. Generate an answer with `chunk_id` citations.
6. Check in code that every cited ID was actually retrieved, and that every number in a claim appears in a passage it cites. Reject any claim that fails.

The financial analyst searches the newest quarter's filings first, and all of them only if those give no answer.

### Evaluation
Write 30 questions by hand from real filings, including 5 that the filings cannot answer. Record the expected source section for each.

| Measure | Target |
|---|---|
| Correct section in the passages kept | At least 80% |
| Cited chunk supports the claim (manual check) | At least 90% |
| Declines unanswerable questions | At least 4 of 5 |

Compare vector-only, hybrid, and hybrid + reranking, and publish the table in the README.

## 6. Data sources

| Data | Source | Notes |
|---|---|---|
| Prices | yfinance | Unofficial and can break; cache everything |
| Financials | SEC EDGAR `companyfacts` API | Free, no key. Use the `filed` date for `as_of` |
| Filings | SEC EDGAR | Needs a User-Agent with contact details; respect rate limits |
| News | Alpaca news API | Free access confirmed. History starts 29 April 2026 (see below) |
| Paper trading | Alpaca paper account | Needed from phase 7 |

Put each source behind an interface (`PriceProvider`, `FundamentalsProvider`, `NewsProvider`) so it can be replaced.

**Known traps:**
- Companies use different XBRL tags for the same item, such as revenue. Use an ordered list of fallback tags.
- Q4 is often not reported separately. Derive it as full year minus the first nine months.
- Restated values appear later. Use only facts with `filed <= as_of`.
- yfinance fundamentals show today's view, so never use them in backtests.

**News findings (checked 23 December 2026):**
- Alpaca returned no articles from before 29 April 2026, so test B cannot start earlier. It is not known whether this start date moves, so keep every downloaded article.
- Alphabet's news is listed under `GOOG`, not `GOOGL`.
- 200 requests per minute. Articles may have only a headline and a short summary.

## 7. Models

The hardware is an RTX 4060 Ti with 8 GB of VRAM.

| Role | Model |
|---|---|
| First choice | `qwen3.5:9b`, if it fits fully on the GPU |
| Fallback | `qwen3.5:4b` |
| Fallback candidate | `granite4.2:8b`, if it beats `qwen3.5:4b` in the model test |
| Comparison | `deepseek-r1:8b` |
| Embeddings and reranker | Small models on CPU, so the GPU stays free for the LLM |
| Optional upgrade | A hosted model for `judge` and `report_writer` only |
| Optional, chosen by the user | Claude through the user's own Claude Code login (`claude_code` profile), for roles without tool calls. This computer only; never for a shared dashboard |

- Use one local LLM for every agent. Swapping local models on 8 GB means constant reloading.
- Allow a model override per role in config, so a weak role can move to a hosted model without code changes.
- Load models through one factory function that reads config. Support Ollama and one hosted API, which can also be reached through the local Claude Code endpoint.
- Set the Ollama context length explicitly. Start at 8192 tokens and keep each prompt under about 6000.
- Run `ollama ps` during a real call. If the model is not 100% on GPU, use the fallback or reduce the context length.
- Accepted exception: `qwen3.5:9b` runs 87% on GPU at 8192 tokens. It reaches 100% at 4096, but then 6000-token prompts do not fit. It took 4.7 s on a 5,500-token prompt, against 2.8 s for `qwen3.5:4b`, and gave more balanced judge answers in the phase 1 test. Recheck after the phase 4 model tests.
- Do tool calls and structured output in separate steps. Combining them is unreliable on small models.
- If output fails validation, retry once with the error message, then mark that analyst as failed. Exception: if only its explanation or a filing answer fails, keep the score, which does not depend on them, and say in the report what is missing.
- Branches are parallel in the graph, but one GPU may still process LLM calls one at a time.

### Is the local model good enough?

Decide by measurement, not by reputation. Run this for each candidate, and again whenever a model or prompt changes.

| Job | Test | Pass mark |
|---|---|---|
| Structured output | 20 fixed prompts | At least 95% valid after one retry |
| Tool calls (Q&A) | 20 questions with a known correct tool | At least 90% correct |
| News sentiment | 100 headlines labelled by hand | At least 80% agreement |
| Explaining metrics | 20 reports checked by hand | No wrong numbers or directions |
| Filing answers | RAG evaluation in section 5 | Targets in section 5 |
| Judge | 10 fixed cases, 5 runs each | Adjustment varies by at most 0.05 between runs |

Also record seconds per call. If a role fails, first simplify its prompt, then move only that role to a hosted model. If the judge still fails, set its adjustment to 0 and keep it as commentary.

## 8. Backtesting

### Trading rules
- Generate signals weekly after Friday's close (or the week's last trading day).
- Execute at the next trading day's open.
- Long only. BUY opens a position at 10% of the portfolio, HOLD keeps the current position, SELL exits.
- Charge 0.10% per trade for costs and slippage.
- Use split- and dividend-adjusted prices consistently.

### Two separate tests

| Test | Strategy | Period |
|---|---|---|
| A | Code only: technical + financial scores | 5 years |
| B | Full system, with sentiment and LLM judge | Only dates after the model's release |

**Why two?** An LLM may already know what happened to a stock before its training ended, so a long LLM backtest would look better than it should. In test B, also run the code-only strategy over the same dates to show whether the LLM added anything.

In test A, develop on the first 3 years and keep the last 2 untouched until the end.

**Compare with:** SPY buy-and-hold and equal-weight buy-and-hold of the same stocks.

**Report:** total return, annual return, volatility, Sharpe ratio, maximum drawdown, number of trades, and time invested.

**State these limits in the README:** the demo stocks were chosen today, so they are already known survivors. Test B is short, so its result is weak evidence. Underperforming the benchmark is an acceptable result; hiding it is not.

Cache every LLM result by ticker, date, model and prompt version so test B can be resumed.

## 9. Paper trading bot

A separate LangGraph graph that uses the same strategy function as the backtest. It connects only to Alpaca's paper account.

```text
weekly schedule -> analyse all stocks -> propose orders (code)
  -> risk limits (code) -> human approval (interrupt)
  -> submit paper orders -> confirm fills -> log and report
```

**Limits, enforced in code:**
- At most 10% of the portfolio per stock at purchase, and no borrowing or short selling
- No new buys after the portfolio falls 3% in a day
- No orders if data is stale or the recommendation is `INSUFFICIENT_DATA`
- A kill switch in config that blocks every order
- The program refuses to start if the broker URL is not the paper endpoint

**Reliability:**
- Give each order a unique ID built from date, ticker and side, so a retry cannot place it twice.
- Check actual positions with the broker before proposing orders. Never rely on local records alone.
- An approval expires at the next market open. No answer means no trade.
- Log every signal, approval, rejection, order and fill.

**Compare** paper results with what the backtest engine would have done on the same dates, and explain any differences.

## 10. Streamlit dashboard

1. **Analyse:** ticker input, live progress by agent, recommendation, three score cards, price chart, bull and bear cases, risk flags, and clickable citations.
2. **Ask:** follow-up questions about the current analysis, showing which tools were used.
3. **Backtest:** equity curve, metrics table, and strategy against benchmarks.
4. **Paper trading:** positions, pending approvals, order history and kill switch status.
5. **How it works:** graph diagram, model test and RAG evaluation results.

Show "Educational project, not financial advice" on every page. Include saved example analyses so the demo works without a GPU or internet connection.

## 11. Project structure

```text
stock-agents/
  CLAUDE.md
  SPEC.md
  README.md
  pyproject.toml
  config.yaml
  .env.example
  src/stock_agents/
    config.py
    llm.py               # model factory
    schemas.py
    data/                # providers and cache
    analysis/            # indicators, ratios, scoring (pure code)
    rag/                 # ingest, retrieve, grade, cite
    agents/              # prompts and node functions
    graph.py
    strategy.py          # shared by backtest and bot
    backtest/
    bot/                 # paper trading graph and broker client
  app/                   # Streamlit
  evals/                 # model test and RAG questions
  tests/
```

**Stack:** Python 3.11+, LangChain 1.x, LangGraph 1.x, Ollama, Chroma, FastEmbed (embeddings and reranker), bm25s, Beautiful Soup, pandas, Pydantic, LangGraph's SQLite checkpointer, Streamlit, Plotly, pytest, ruff. Pin exact versions in a lockfile. LangSmith tracing is optional.

## 12. Build plan

Finish and test each phase before starting the next.

### Phase 1: foundations
- [x] Repo setup, config, model factory with per-role overrides
- [x] Structured-output and speed test for each model; news API check
- [x] Price, financials and news providers with cache
- **Done when:** all three data types load for all 10 stocks at any `as_of` date, and tests prove that later data is excluded.

### Phase 2: scoring
- [x] Indicators, ratios and scoring
- **Done when:** a command prints technical and financial scores for all 10 stocks, and values match hand-checked examples.

### Phase 3: RAG
- [x] Filing ingestion and metadata
- [x] Hybrid retrieval, then reranking
- [x] Relevance grading, query retry and citation checks
- [x] 30-question evaluation comparing the three retrieval setups. The claim check reached 88% against a target of 90%; accepted, and explained in the README.
- **Done when:** the evaluation table exists and meets the targets, or the misses are explained.

### Phase 4: multi-agent graph
- [x] Three parallel analysts with checkpoints. News labels reached 60% agreement on new headlines against a target of 80%; accepted, and explained in the README.
- [x] Bull, bear and judge; risk checks; report writer. The judge failed its test, so it only comments; explained in the README.
- [x] Remaining model tests from section 7, except tool calls (moved to phase 5). The explanations missed their target of no wrong numbers or directions. Claude marked them, not a person; explained in the README.
- **Done when:** a command produces a full cited report, and a failed analyst is handled correctly.

### Phase 5: dashboard and Q&A
- [ ] Analyse page with live progress
- [ ] Router, Q&A agent and Ask page
- [ ] Tool-call test from section 7: 20 questions, at least 90% correct (moved from phase 4, because it needs the Q&A agent)
- [ ] Saved examples for an offline demo
- **Done when:** someone else can analyse a stock and ask about it without help.

### Phase 6: backtesting
- [ ] Shared strategy function and backtest engine
- [ ] Test A, then test B
- [ ] Backtest page
- **Done when:** both tests are reported against both benchmarks, with limitations.

### Phase 7: paper trading bot
- [ ] Broker client, risk limits and kill switch
- [ ] Approval step, order submission and fill checks
- [ ] Weekly schedule and Paper trading page
- **Done when:** the bot completes four weekly cycles without duplicate or unapproved orders.

### Phase 8: presentation
- [ ] README with diagram, results and limitations
- [ ] How it works page
- [ ] 2-3 minute demo video
- **Done when:** a new user can follow the README from clone to first report.

**The project is ready to show from phase 5.** Update the README at the end of every phase.

## 13. Required tests

- Indicators match hand-checked values
- Data with a date after `as_of` never appears (prices, facts, filings, news)
- Q4 derivation and fallback XBRL tags work
- Score formula handles missing and failed analysts
- Judge adjustment cannot exceed 0.15
- Citations to chunks that were not retrieved are rejected
- Backtest trades at the next open and charges costs
- The full graph runs with a fake LLM and no network
- The bot refuses a non-paper endpoint, respects every limit, and never sends the same order twice
- No order is sent without a valid approval

## 14. Possible future extensions

Not part of the build plan. Do not build these without a separate decision.

- **Insider trades (SEC Form 4):** a possible extra signal from share purchases and sales by a company's directors, executives and large shareholders. They must normally report within two business days. Count a trade from the date it was filed, not the date it was made, so the `as_of` rule holds. Give purchases more weight than sales, and ignore share grants, option exercises and tax withholding. Test whether it adds anything before including it in a score.
