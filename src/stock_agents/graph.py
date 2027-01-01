"""The analysis graph: three parallel analysts, a debate, risk checks and a report."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from stock_agents.agents.analysts import financial_analyst, sentiment_analyst, technical_analyst
from stock_agents.agents.debate import bear, bull, judge
from stock_agents.agents.report import report_writer
from stock_agents.agents.services import Services
from stock_agents.analysis.prices import adjust_prices
from stock_agents.analysis.risk import (
    coverage_flags,
    earnings_flags,
    volatility,
    volatility_flags,
)
from stock_agents.analysis.scoring import combine_analysts
from stock_agents.data.filings import FilingsDataError
from stock_agents.data.fundamentals import FundamentalsDataError
from stock_agents.data.news import NewsDataError
from stock_agents.data.prices import PriceDataError
from stock_agents.schemas import AnalysisState, AnalystReport

ANALYSTS = {
    "technical_analyst": technical_analyst,
    "financial_analyst": financial_analyst,
    "sentiment_analyst": sentiment_analyst,
}


def load_data(state: AnalysisState, runtime: Runtime[Services]) -> dict:
    """Fill the caches once, so the parallel analysts do not download the same file twice."""
    services = runtime.context
    loaders = {
        "prices": services.prices.get_prices,
        "fundamentals": services.fundamentals.get_fundamentals,
        "news": services.news.get_news,
        "filings": services.index_filings,
    }
    errors = {}
    for name, load in loaders.items():
        try:
            load(state["ticker"], state["as_of"])
        except (PriceDataError, FundamentalsDataError, NewsDataError, FilingsDataError) as error:
            errors[name] = str(error)
    return {"data_errors": errors}


def combine_scores(state: AnalysisState, runtime: Runtime[Services]) -> dict:
    base_score = combine_analysts(state["reports"], runtime.context.config.scoring)
    if base_score is None:
        return {
            "base_score": None,
            "final_score": None,
            "recommendation": "INSUFFICIENT_DATA",
        }
    return {"base_score": base_score}


def enough_data(state: AnalysisState) -> str:
    return "report_writer" if state["base_score"] is None else "bull"


def risk_check(state: AnalysisState, runtime: Runtime[Services]) -> dict:
    services, errors = runtime.context, state["data_errors"]
    ticker, as_of, config = state["ticker"], state["as_of"], services.config.risk
    flags = coverage_flags(state["reports"], config)
    if "prices" in errors:
        flags.append("Volatility unknown: prices could not be loaded.")
    else:
        close = adjust_prices(services.prices.get_prices(ticker, as_of))["close"]
        flags += volatility_flags(volatility(close, config.volatility_days), config)
    try:
        flags += earnings_flags(services.earnings_dates(ticker, as_of), as_of, config)
    except FilingsDataError as error:
        flags.append(f"Next earnings date unknown: {error}")
    return {"risk_flags": flags}


def build_graph(checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    graph = StateGraph(AnalysisState, context_schema=Services)
    graph.add_node("load_data", load_data)
    graph.add_node("combine_scores", combine_scores)
    graph.add_edge(START, "load_data")
    for name, node in ANALYSTS.items():
        graph.add_node(name, node)
        graph.add_edge("load_data", name)
    graph.add_edge(list(ANALYSTS), "combine_scores")  # waits for all three
    graph.add_conditional_edges("combine_scores", enough_data, ["bull", "report_writer"])
    for name, node in {"bull": bull, "bear": bear, "judge": judge}.items():
        graph.add_node(name, node)
    graph.add_node("risk_check", risk_check)
    graph.add_edge("bull", "bear")
    graph.add_edge("bear", "judge")
    graph.add_edge("judge", "risk_check")
    graph.add_node("report_writer", report_writer)
    graph.add_edge("risk_check", "report_writer")
    graph.add_edge("report_writer", END)
    return graph.compile(checkpointer=checkpointer)


@contextmanager
def open_checkpoints(path: Path) -> Iterator[SqliteSaver]:
    """Only our own report type may be loaded from the file, not any class it names."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serde = JsonPlusSerializer(allowed_msgpack_modules=[AnalystReport])
    # The analysts save from different threads. SqliteSaver has its own lock.
    with closing(sqlite3.connect(path, check_same_thread=False)) as connection:
        yield SqliteSaver(connection, serde=serde)


def run_analysis(
    graph: CompiledStateGraph, ticker: str, as_of: date, services: Services, new: bool = False
) -> AnalysisState:
    """Return the saved result if there is one, finish a stopped run, or start a new one."""
    models = services.config.models
    # With the model names, a stopped run never continues on a different model.
    thread = f"{ticker}-{as_of}-{models.default}-{models.describe()}"
    config = {"configurable": {"thread_id": thread}}
    saved = graph.get_state(config)
    finished = saved.created_at and not saved.next
    # A run finished by an earlier version of this graph has no report.
    if new or (finished and "report_md" not in saved.values):
        graph.checkpointer.delete_thread(thread)
        saved = graph.get_state(config)
    elif finished:
        return saved.values
    # None continues from the last checkpoint. New input would add to the old reports instead.
    start = None if saved.created_at else {"ticker": ticker, "as_of": as_of, "reports": []}
    # "sync" saves each step before the next one starts, so a crash loses at most one step.
    return graph.invoke(start, config, context=services, durability="sync")
