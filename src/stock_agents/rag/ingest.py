"""Index a stock's filings: `python -m stock_agents.rag.ingest [TICKER ...] [--as-of DATE]`."""

import argparse
from collections import Counter
from datetime import date, datetime

from langchain_chroma import Chroma
from pydantic import BaseModel

from stock_agents.config import RagConfig, load_config
from stock_agents.data.common import NEW_YORK
from stock_agents.data.filings import (
    Filing,
    FilingsDataError,
    FilingsProvider,
    SecFilingsProvider,
)
from stock_agents.rag.parse import CountTokens, Section, parse_filing
from stock_agents.rag.store import CpuEmbeddings, open_store


class IngestResult(BaseModel):
    """What happened to one filing. `problem` is set if its main section is missing."""

    filing: Filing
    already_indexed: bool = False
    chunks: dict[str, int] = {}
    problem: str | None = None


def ingest(
    ticker: str,
    as_of: date,
    provider: FilingsProvider,
    store: Chroma,
    count_tokens: CountTokens,
    config: RagConfig,
) -> list[IngestResult]:
    """Index the filings that were public on `as_of`, skipping those already in the store."""
    filings = provider.list_filings(ticker, as_of, config.filings)
    if not filings:
        raise FilingsDataError(f"no filings for {ticker} on or before {as_of}")
    results = []
    for filing in filings:
        if store.get(where={"accession": filing.accession}, limit=1, include=[])["ids"]:
            results.append(IngestResult(filing=filing, already_indexed=True))
        else:
            results.append(_ingest_filing(filing, provider, store, count_tokens, config))
    return results


def _ingest_filing(
    filing: Filing,
    provider: FilingsProvider,
    store: Chroma,
    count_tokens: CountTokens,
    config: RagConfig,
) -> IngestResult:
    chunks = [
        (document.url, chunk)
        for document in provider.get_documents(filing)
        for chunk in parse_filing(
            document.html, filing.form, count_tokens, config.max_chunk_tokens, config.overlap_tokens
        )
    ]
    sections = Counter(chunk.section for _, chunk in chunks)
    main_section = "Earnings Release" if filing.form == "8-K" else "MD&A"
    problem = None if sections[main_section] else f"no {main_section} section found"
    if not chunks:
        return IngestResult(filing=filing, problem=problem)

    ids = [chunk_id(filing, number) for number in range(1, len(chunks) + 1)]
    if store.get(ids=ids, include=[])["ids"]:
        raise RuntimeError(f"chunk IDs of {filing.accession} are already used by another filing")
    # One call, so an interrupted run cannot leave a filing half indexed.
    store.add_texts(
        texts=[f"{chunk_label(filing, chunk.section)}\n{chunk.text}" for _, chunk in chunks],
        metadatas=[
            {
                "chunk_id": id_,
                "ticker": filing.ticker,
                "form": filing.form,
                "section": chunk.section,
                "period_end": filing.period_end.isoformat(),
                "filed_at": date_number(filing.filed_at),
                "url": url,
                "accession": filing.accession,
            }
            for id_, (url, chunk) in zip(ids, chunks, strict=True)
        ],
        ids=ids,
    )
    return IngestResult(filing=filing, chunks=dict(sections), problem=problem)


def chunk_label(filing: Filing, section: Section) -> str:
    """The first line of every chunk, because its own text rarely says what period it covers."""
    if filing.form == "8-K":  # its `period_end` is the day of the announcement
        return f"{filing.company} earnings release, published {_written_date(filing.filed_at)}"
    report = {"10-K": "annual report", "10-Q": "quarterly report"}[filing.form]
    return f"{filing.company} {report}, {section}, period ended {_written_date(filing.period_end)}"


def _written_date(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def chunk_id(filing: Filing, number: int) -> str:
    """Readable and short, because the LLM has to copy it: AAPL-10K-20261103-012."""
    form = filing.form.replace("-", "")
    return f"{filing.ticker}-{form}-{date_number(filing.filed_at)}-{number:03d}"


def date_number(day: date) -> int:
    """20261103. Chroma compares numbers, not dates, in `filed_at <= as_of`."""
    return day.year * 10000 + day.month * 100 + day.day


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tickers", nargs="*", default=config.demo_tickers)
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(NEW_YORK).date(), metavar="DATE"
    )
    args = parser.parse_args()
    provider = SecFilingsProvider(config.data.cache_path, config.data.predecessor_ciks)
    embeddings = CpuEmbeddings(config.rag.embedding_model, config.data.cache_path)
    store = open_store(config, embeddings)
    for ticker in args.tickers:
        print(ticker, flush=True)
        try:
            results = ingest(
                ticker, args.as_of, provider, store, embeddings.count_tokens, config.rag
            )
        except FilingsDataError as error:
            print(f"  FAILED: {error}")
            continue
        for result in results:
            details = ", ".join(f"{name} {n}" for name, n in result.chunks.items())
            status = "already indexed" if result.already_indexed else details
            warning = f"  WARNING: {result.problem}" if result.problem else ""
            print(f"  {result.filing.form:<5} {result.filing.filed_at}  {status}{warning}")


if __name__ == "__main__":
    main()
