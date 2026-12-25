from datetime import date

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from stock_agents.config import PROJECT_ROOT, Config
from stock_agents.data.filings import Document, Filing, FilingsDataError
from stock_agents.rag.ingest import date_number, ingest
from stock_agents.rag.store import open_store

REPORT = "<p>Item 7. Management's Discussion and Analysis</p><p>" + "Sales grew. " * 40 + "</p>"
RELEASE = "<p>Record quarter</p>"


def words(text: str) -> int:
    return len(text.split())


def filing(form: str, filed: str) -> Filing:
    return Filing(
        ticker="AAA",
        company="Triple A Inc.",
        form=form,
        accession=f"{form}-{filed}",
        filed_at=date.fromisoformat(filed),
        period_end=date(2026, 3, 31),
        folder_url="https://example.com/",
        main_document="main.htm",
    )


class FakeFilings:
    def __init__(self, documents: dict[Filing, str]) -> None:
        self.documents = documents
        self.downloads = 0

    def list_filings(self, ticker, as_of, counts):
        return [filing for filing in self.documents if filing.filed_at <= as_of]

    def get_documents(self, filing):
        self.downloads += 1
        return [Document(url=filing.folder_url + "main.htm", html=self.documents[filing])]


@pytest.fixture
def config(raw_config, tmp_path) -> Config:
    raw_config["data"]["cache_dir"] = str(tmp_path)  # an absolute path replaces the project root
    config = Config.model_validate(raw_config)
    assert PROJECT_ROOT not in config.data.cache_path.parents
    return config


@pytest.fixture
def store(config):
    return open_store(config, DeterministicFakeEmbedding(size=8))


def run(provider, store, config, as_of=date(2026, 12, 1)):
    return ingest("AAA", as_of, provider, store, words, config.rag)


def test_chunks_are_stored_with_metadata(store, config):
    [result] = run(FakeFilings({filing("10-Q", "2026-05-02"): REPORT}), store, config)
    assert result.problem is None and result.chunks["MD&A"] > 1
    stored = store.get(ids=["AAA-10Q-20260502-001"])
    assert stored["metadatas"] == [
        {
            "chunk_id": "AAA-10Q-20260502-001",
            "ticker": "AAA",
            "form": "10-Q",
            "section": "MD&A",
            "period_end": "2026-03-31",
            "filed_at": 20260502,
            "url": "https://example.com/main.htm",
            "accession": "10-Q-2026-05-02",
        }
    ]


def test_every_chunk_starts_with_its_label(store, config):
    run(FakeFilings({filing("10-Q", "2026-05-02"): REPORT}), store, config)
    label = "Triple A Inc. quarterly report, MD&A, period ended March 31, 2026\n"
    texts = store.get()["documents"]
    assert len(texts) > 1 and all(text.startswith(label) for text in texts)


def test_earnings_release_label_does_not_call_the_announcement_a_period_end(store, config):
    run(FakeFilings({filing("8-K", "2026-05-01"): RELEASE}), store, config)
    [text] = store.get()["documents"]
    assert text == "Triple A Inc. earnings release, published May 1, 2026\nRecord quarter"


def test_indexed_filings_are_skipped(store, config):
    provider = FakeFilings({filing("8-K", "2026-05-01"): RELEASE})
    run(provider, store, config)
    [again] = run(provider, store, config)
    assert again.already_indexed
    assert (provider.downloads, len(store.get()["ids"])) == (1, 1)


def test_store_can_be_filtered_by_filing_date(store, config):
    provider = FakeFilings(
        {filing("8-K", "2026-05-01"): RELEASE, filing("8-K", "2026-08-01"): RELEASE}
    )
    run(provider, store, config)
    before = {"filed_at": {"$lte": date_number(date(2026, 7, 31))}}
    found = store.similarity_search("quarter", k=5, filter=before)
    assert [document.metadata["filed_at"] for document in found] == [20260501]


def test_missing_main_section_is_reported(store, config):
    [result] = run(FakeFilings({filing("10-K", "2026-02-02"): "<p>empty</p>"}), store, config)
    assert result.problem == "no MD&A section found"


def test_two_filings_never_share_chunk_ids(store, config):
    first = filing("8-K", "2026-05-01")
    second = first.model_copy(update={"accession": "other"})
    with pytest.raises(RuntimeError, match="already used"):
        run(FakeFilings({first: RELEASE, second: RELEASE}), store, config)


def test_no_filings_is_an_error(store, config):
    with pytest.raises(FilingsDataError, match="no filings"):
        run(FakeFilings({}), store, config)
