"""What the graph's nodes need from outside: data, filing search and models.

LangGraph passes this to each node as runtime context, so it is never saved in a checkpoint and
tests can replace every part.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from langchain_core.language_models import BaseChatModel

from stock_agents.config import Config, Role
from stock_agents.data.filings import SecFilingsProvider
from stock_agents.data.fundamentals import FundamentalsProvider, SecFundamentalsProvider
from stock_agents.data.news import AlpacaNewsProvider, NewsProvider
from stock_agents.data.prices import PriceProvider, YahooPriceProvider
from stock_agents.llm import get_model
from stock_agents.rag.ingest import ingest
from stock_agents.rag.retrieve import Passage, retrieve
from stock_agents.rag.store import CpuEmbeddings, CpuReranker, open_store

# Two years of quarterly releases. Estimating the next date needs one year, and some companies
# publish extra ones.
EARNINGS_RELEASES = 8


@dataclass(frozen=True)
class Services:
    config: Config
    prices: PriceProvider
    fundamentals: FundamentalsProvider
    news: NewsProvider
    index_filings: Callable[[str, date], object]  # ticker, as_of
    # search text, ticker, as_of, recent filings only
    search_filings: Callable[[str, str, date, bool], list[Passage]]
    earnings_dates: Callable[[str, date], list[date]]  # past releases, by ticker and as_of
    get_model: Callable[[Role], BaseChatModel]


def real_services(config: Config) -> Services:
    data, rag = config.data, config.rag
    embeddings = CpuEmbeddings(rag.embedding_model, data.cache_path)
    store = open_store(config, embeddings)
    rerank = CpuReranker(rag.reranker_model, data.cache_path)
    filings = SecFilingsProvider(data.cache_path, data.predecessor_ciks)
    return Services(
        config=config,
        prices=YahooPriceProvider(data.cache_path, data.price_start),
        fundamentals=SecFundamentalsProvider(data.cache_path, data.predecessor_ciks),
        news=AlpacaNewsProvider(data),
        index_filings=lambda ticker, as_of: ingest(
            ticker, as_of, filings, store, embeddings.count_tokens, rag
        ),
        search_filings=lambda text, ticker, as_of, recent_only: retrieve(
            text, ticker, as_of, store, rerank, rag, recent_only=recent_only
        ),
        earnings_dates=lambda ticker, as_of: [
            filing.filed_at
            for filing in filings.list_filings(ticker, as_of, {"8-K": EARNINGS_RELEASES})
        ],
        get_model=lambda role: get_model(role, config),
    )
