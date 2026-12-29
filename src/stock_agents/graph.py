"""The analysis graph: load data, run three analysts in parallel, combine their scores."""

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
from stock_agents.agents.services import Services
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
        return {"base_score": None, "recommendation": "INSUFFICIENT_DATA"}
    return {"base_score": base_score}


def build_graph(checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    graph = StateGraph(AnalysisState, context_schema=Services)
    graph.add_node("load_data", load_data)
    graph.add_node("combine_scores", combine_scores)
    graph.add_edge(START, "load_data")
    for name, node in ANALYSTS.items():
        graph.add_node(name, node)
        graph.add_edge("load_data", name)
    graph.add_edge(list(ANALYSTS), "combine_scores")  # waits for all three
    graph.add_edge("combine_scores", END)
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
    thread = f"{ticker}-{as_of}-{services.config.models.default}"
    config = {"configurable": {"thread_id": thread}}
    if new:
        graph.checkpointer.delete_thread(thread)
    saved = graph.get_state(config)
    if saved.created_at and not saved.next:
        return saved.values
    # None continues from the last checkpoint. New input would add to the old reports instead.
    start = None if saved.created_at else {"ticker": ticker, "as_of": as_of, "reports": []}
    # "sync" saves each step before the next one starts, so a crash loses at most one step.
    return graph.invoke(start, config, context=services, durability="sync")
