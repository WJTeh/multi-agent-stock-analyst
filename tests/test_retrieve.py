from datetime import date

import pytest
from langchain_core.embeddings import Embeddings
from pydantic import ValidationError

from stock_agents.config import Config
from stock_agents.rag.retrieve import (
    PASSAGE_TAG_TOKENS,
    estimate_llm_tokens,
    fuse_rankings,
    keyword_search,
    retrieve,
)
from stock_agents.rag.store import open_store

LATEST = date(2026, 12, 1)
# Text -> its direction. The question points along the first axis.
VECTORS = {
    "question about tariffs": [1.0, 0.0],
    "costs rose sharply": [1.0, 0.1],
    "prices went up": [1.0, 0.2],
    "margins were flat": [1.0, 0.5],
    "import duties hurt": [1.0, 0.8],
    "tariffs lowered profit": [0.0, 1.0],
}


class FakeEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [VECTORS[text] for text in texts]

    def embed_query(self, text):
        return VECTORS[text]


@pytest.fixture
def config(raw_config, tmp_path) -> Config:
    raw_config["data"]["cache_dir"] = str(tmp_path)
    return Config.model_validate(raw_config)  # 4 candidates, 2 results


@pytest.fixture
def store(config):
    store = open_store(config, FakeEmbeddings())
    for number, text in enumerate(list(VECTORS)[1:], start=1):
        add(store, f"AAA-{number}", text)
    return store


def add(store, id_: str, text: str, filed_at: int = 20260502) -> None:
    metadata = {
        "chunk_id": id_,
        "ticker": id_.split("-")[0],
        "form": "10-Q",
        "section": "MD&A",
        "period_end": "2026-03-31",
        "filed_at": filed_at,
        "url": "https://example.com/main.htm",
        "accession": "1",
    }
    store.add_texts([text], [metadata], ids=[id_])


def no_rerank(question, texts):
    raise AssertionError("the reranker must not be used")


def search(store, config, method, rerank=no_rerank, as_of=LATEST, ticker="AAA"):
    found = retrieve("question about tariffs", ticker, as_of, store, rerank, config.rag, method)
    return [passage.chunk_id for passage in found]


def test_vector_search_orders_by_similarity(store, config):
    assert search(store, config, "vector") == ["AAA-1", "AAA-2"]


def test_hybrid_adds_a_keyword_match_that_vector_search_missed(store, config):
    # AAA-5 is the only text with the word "tariffs" but has the least similar vector.
    assert "AAA-5" in search(store, config, "hybrid")


def test_reranker_sees_only_the_candidates_and_sets_the_order(store, config):
    seen = []

    def rerank(question, texts):
        seen.extend(texts)
        return [float("duties" in text) * 2 + ("flat" in text) for text in texts]

    # Five chunks match, but only four candidates may reach the reranker.
    add(store, "BBB-1", "import duties hurt")
    result = search(store, config, "hybrid_rerank", rerank)
    assert len(seen) == config.rag.candidates
    assert result[0] == "AAA-3"  # AAA-4 was fused last, so it was cut


@pytest.mark.parametrize("method", ["vector", "hybrid", "hybrid_rerank"])
def test_later_filings_and_other_tickers_never_appear(store, config, method):
    add(store, "AAA-9", "tariffs lowered profit", filed_at=20260801)
    add(store, "BBB-1", "tariffs lowered profit")
    config = config.model_copy(update={"rag": config.rag.model_copy(update={"results": 20})})
    config = config.model_copy(update={"rag": config.rag.model_copy(update={"candidates": 20})})

    def rerank(question, texts):
        return [0.0] * len(texts)

    day_before = search(store, config, method, rerank, as_of=date(2026, 7, 31))
    assert sorted(day_before) == ["AAA-1", "AAA-2", "AAA-3", "AAA-4", "AAA-5"]
    assert "AAA-9" in search(store, config, method, rerank, as_of=date(2026, 8, 1))


def test_nothing_indexed_gives_an_empty_list(store, config):
    assert search(store, config, "hybrid_rerank", ticker="CCC") == []
    assert search(store, config, "hybrid_rerank", as_of=date(2026, 5, 1)) == []


def test_passage_carries_its_source(store, config):
    [first, _] = retrieve(
        "question about tariffs", "AAA", LATEST, store, no_rerank, config.rag, "vector"
    )
    assert (first.text, first.section) == ("costs rose sharply", "MD&A")
    assert (first.filed_at, first.period_end) == (date(2026, 5, 2), date(2026, 3, 31))


def test_fusion_matches_hand_calculation():
    # b: 1/62 + 1/61 = 0.0325, a: 1/61 = 0.0164, c: 1/62 = 0.0161
    assert fuse_rankings([["a", "b"], ["b", "c"]]) == ["b", "a", "c"]


def test_keyword_search_ignores_texts_without_a_match():
    texts = {"1": "tariffs and more tariffs", "2": "weather report", "3": "tariffs on steel parts"}
    assert set(keyword_search("the tariffs?", texts, 5)) == {"1", "3"}
    assert len(keyword_search("tariffs", texts, 1)) == 1
    assert keyword_search("zebra", texts, 5) == []
    assert keyword_search("the of?", texts, 5) == []


def test_results_cannot_exceed_candidates(raw_config):
    raw_config["rag"]["results"] = 5
    with pytest.raises(ValidationError, match="results must not exceed candidates"):
        Config.model_validate(raw_config)


def test_lowest_ranked_passage_is_dropped_when_the_prompt_is_full(store, config):
    cost = estimate_llm_tokens("costs rose sharply") + PASSAGE_TAG_TOKENS
    for limit, expected in [(cost, ["AAA-1"]), (cost - 1, []), (2 * cost, ["AAA-1", "AAA-2"])]:
        rag = config.rag.model_copy(update={"max_passage_tokens": limit})
        assert search(store, config.model_copy(update={"rag": rag}), "vector") == expected


def test_digits_cost_more_than_letters():
    assert estimate_llm_tokens("1234567890") > 3 * estimate_llm_tokens("abcdefghij")


def test_recent_search_covers_the_newest_report_and_its_earnings_release(store, config):
    add(store, "AAA-7", "prices went up", filed_at=20260725)  # 7 days before the next report
    add(store, "AAA-8", "margins were flat", filed_at=20260801)
    add(store, "AAA-9", "costs rose sharply", filed_at=20261101)

    def recent(as_of):
        found = retrieve(
            "question about tariffs",
            "AAA",
            as_of,
            store,
            no_rerank,
            config.rag,
            "vector",
            recent_only=True,
        )
        return [passage.chunk_id for passage in found]

    assert recent(date(2026, 8, 31)) == ["AAA-7", "AAA-8"]  # not May, and not the future
    assert recent(date(2026, 11, 30)) == ["AAA-9"]
    assert recent(date(2026, 1, 1)) == []
