"""Find filing passages: `python -m stock_agents.rag.retrieve TICKER "QUESTION" [--as-of DATE]`."""

import argparse
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Literal, get_args

import bm25s
from langchain_chroma import Chroma
from pydantic import BaseModel

from stock_agents.config import RagConfig, load_config
from stock_agents.data.common import NEW_YORK
from stock_agents.rag.ingest import date_number
from stock_agents.rag.store import CpuEmbeddings, CpuReranker, open_store

# The evaluation compares these three. Agents use the last one.
Method = Literal["vector", "hybrid", "hybrid_rerank"]
# Scores a list of texts against a question. Higher is more relevant.
Rerank = Callable[[str, list[str]], list[float]]

# From the original reciprocal rank fusion paper. It softens the lead of the very top ranks.
RRF_K = 60
# The ID, section and dates that are shown to the LLM with each passage.
PASSAGE_TAG_TOKENS = 75


class Passage(BaseModel):
    """One retrieved chunk, with what is needed to cite it."""

    chunk_id: str
    text: str
    form: str
    section: str
    period_end: date
    filed_at: date
    url: str


def retrieve(
    question: str,
    ticker: str,
    as_of: date,
    store: Chroma,
    rerank: Rerank,
    config: RagConfig,
    method: Method = "hybrid_rerank",
    recent_only: bool = False,
) -> list[Passage]:
    """The best passages first. Empty if no filing was indexed for the ticker by `as_of`.

    `recent_only` searches just the newest quarter's filings, see `recent_days` in the config.
    """
    conditions: list[dict] = [{"ticker": ticker}, {"filed_at": {"$lte": date_number(as_of)}}]
    if recent_only:
        start = _recent_start(store, conditions, config.recent_days)
        if start is None:
            return []
        conditions.append({"filed_at": {"$gte": date_number(start)}})
    allowed = {"$and": conditions}
    # Both searches see only these chunks, so BM25 word counts cannot leak later filings either.
    stored = store.get(where=allowed, include=["documents", "metadatas"])
    if not stored["ids"]:
        return []
    texts = dict(zip(stored["ids"], stored["documents"], strict=True))
    metadata = dict(zip(stored["ids"], stored["metadatas"], strict=True))

    found = store.similarity_search(question, k=config.candidates, filter=allowed)
    ids = [document.metadata["chunk_id"] for document in found]
    if method != "vector":
        ids = fuse_rankings([ids, keyword_search(question, texts, config.candidates)])
        ids = ids[: config.candidates]
    if method == "hybrid_rerank":
        scores = dict(zip(ids, rerank(question, [texts[id_] for id_ in ids]), strict=True))
        ids = sorted(ids, key=scores.__getitem__, reverse=True)
    best = [_to_passage(texts[id_], metadata[id_]) for id_ in ids[: config.results]]
    return fit_prompt(best, config.max_passage_tokens)


def keyword_search(question: str, texts: dict[str, str], limit: int) -> list[str]:
    """IDs of the texts that share words with the question, best BM25 score first."""
    [words] = bm25s.tokenize(question, return_ids=False, show_progress=False)
    if not words:
        return []
    # A few hundred chunks per stock index in milliseconds, so nothing is saved to disk.
    index = bm25s.BM25()
    corpus = bm25s.tokenize(list(texts.values()), return_ids=False, show_progress=False)
    index.index(corpus, show_progress=False)
    scores = dict(zip(texts, index.get_scores(words), strict=True))
    matches = [id_ for id_ in texts if scores[id_] > 0]
    return sorted(matches, key=scores.__getitem__, reverse=True)[:limit]


def fuse_rankings(rankings: list[list[str]]) -> list[str]:
    """Reciprocal rank fusion: each list adds 1 / (RRF_K + rank) to an ID's score.

    It uses ranks because vector and BM25 scores are on different scales.
    """
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, id_ in enumerate(ranking, start=1):
            scores[id_] = scores.get(id_, 0) + 1 / (RRF_K + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)


def fit_prompt(passages: list[Passage], max_tokens: int) -> list[Passage]:
    """Drop the lowest-ranked passages that do not fit. Ollama cuts long prompts silently."""
    total = 0
    for count, passage in enumerate(passages):
        total += estimate_llm_tokens(passage.text) + PASSAGE_TAG_TOKENS
        if total > max_tokens:
            return passages[:count]
    return passages


def estimate_llm_tokens(text: str) -> int:
    """Within about 11% of the real count for qwen3.5 on 80 filing chunks.

    The LLM spends at least one token per digit, so a table can cost far more than the embedding
    model's count suggests.
    """
    digits = sum(char.isdigit() for char in text)
    letters = sum(char.isalpha() for char in text)
    symbols = sum(not char.isalnum() and not char.isspace() for char in text)
    return round(1.25 * digits + symbols + 0.19 * letters)


def _recent_start(store: Chroma, conditions: list[dict], days: int) -> date | None:
    """Counted from the newest 10-K or 10-Q, so a later 8-K cannot push that report out."""
    reports = {"$and": [*conditions, {"form": {"$in": ["10-K", "10-Q"]}}]}
    filed = [
        item["filed_at"] for item in store.get(where=reports, include=["metadatas"])["metadatas"]
    ]
    return _to_date(max(filed)) - timedelta(days=days) if filed else None


def _to_date(number: int) -> date:
    return datetime.strptime(str(number), "%Y%m%d").date()


def _to_passage(text: str, metadata: dict) -> Passage:
    return Passage.model_validate(
        {**metadata, "text": text, "filed_at": _to_date(metadata["filed_at"])}
    )


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument("question")
    parser.add_argument("--method", choices=get_args(Method), default="hybrid_rerank")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(NEW_YORK).date(), metavar="DATE"
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # some consoles cannot print every symbol
    cache_path = config.data.cache_path
    store = open_store(config, CpuEmbeddings(config.rag.embedding_model, cache_path))
    rerank = CpuReranker(config.rag.reranker_model, cache_path)
    passages = retrieve(
        args.question, args.ticker, args.as_of, store, rerank, config.rag, args.method
    )
    if not passages:
        print(f"No filings indexed for {args.ticker} on or before {args.as_of}.")
    for passage in passages:
        print(f"[{passage.chunk_id}] {passage.section}, filed {passage.filed_at}\n{passage.url}")
        print(f"{passage.text[:400]}\n")


if __name__ == "__main__":
    main()
