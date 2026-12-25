import json
from datetime import date, datetime

import pytest

from stock_agents.data.common import NEW_YORK
from stock_agents.data.filings import SUBMISSIONS_URL, FilingsDataError, SecFilingsProvider
from stock_agents.data.sec import TICKERS_URL

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=NEW_YORK)
COUNTS = {"10-K": 1, "10-Q": 2, "8-K": 1}


def columns(*rows: tuple[str, str, str]) -> dict:
    """(form, filing date, 8-K items) as the SEC sends them: one list per column."""
    return {
        "form": [form for form, _, _ in rows],
        "filingDate": [filed for _, filed, _ in rows],
        "reportDate": ["2026-01-31"] * len(rows),
        "accessionNumber": [f"{form}-{filed}" for form, filed, _ in rows],
        "primaryDocument": ["main.htm"] * len(rows),
        "items": [items for _, _, items in rows],
    }


RECENT = columns(
    ("8-K", "2026-11-05", "5.02"),  # not an earnings release
    ("10-Q", "2026-11-02", ""),
    ("8-K", "2026-11-01", "2.02,9.01"),
    ("10-K/A", "2026-09-01", ""),
    ("10-Q", "2026-08-02", ""),
    ("10-Q", "2026-05-02", ""),
)
OLDER = columns(("10-K", "2026-02-02", ""), ("8-K", "2026-02-01", "2.02"))


class FakeSec:
    def __init__(self) -> None:
        self.pages = {
            TICKERS_URL: json.dumps({"0": {"ticker": "AAA", "cik_str": 1}}),
            self.listing(1): json.dumps(
                {
                    "name": "Triple A Inc.",
                    "filings": {"recent": RECENT, "files": [{"name": "older.json"}]},
                }
            ),
            SUBMISSIONS_URL.format(name="older.json"): json.dumps(OLDER),
        }
        self.calls: list[str] = []

    @staticmethod
    def listing(cik: int) -> str:
        return SUBMISSIONS_URL.format(name=f"CIK{cik:010d}.json")

    def __call__(self, url: str) -> str:
        self.calls.append(url)
        return self.pages[url]


def provider(tmp_path, sec, predecessors=None, now=NOW) -> SecFilingsProvider:
    return SecFilingsProvider(tmp_path, predecessors or {}, get_text=sec, now=lambda: now)


def listed(filings) -> list[tuple[str, str]]:
    return [(filing.form, str(filing.filed_at)) for filing in filings]


def test_latest_filings_of_each_form_including_older_pages(tmp_path):
    filings = provider(tmp_path, FakeSec()).list_filings("AAA", date(2026, 11, 30), COUNTS)
    assert listed(filings) == [
        ("10-K", "2026-02-02"),
        ("10-Q", "2026-11-02"),
        ("10-Q", "2026-08-02"),
        ("8-K", "2026-11-01"),
    ]


def test_filings_after_as_of_never_appear(tmp_path):
    filings = provider(tmp_path, FakeSec()).list_filings("AAA", date(2026, 11, 1), COUNTS)
    assert listed(filings) == [
        ("10-K", "2026-02-02"),
        ("10-Q", "2026-08-02"),
        ("10-Q", "2026-05-02"),
        ("8-K", "2026-11-01"),
    ]


def test_predecessor_company_fills_in_missing_forms(tmp_path):
    sec = FakeSec()
    sec.pages[sec.listing(1)] = json.dumps(
        {
            "name": "Triple A Inc.",
            "filings": {"recent": columns(("10-Q", "2026-11-02", "")), "files": []},
        }
    )
    sec.pages[sec.listing(2)] = json.dumps(
        {"name": "Triple A Inc.", "filings": {"recent": OLDER, "files": []}}
    )
    filings = provider(tmp_path, sec, {"AAA": [2]}).list_filings("AAA", date(2026, 11, 30), COUNTS)
    assert listed(filings) == [
        ("10-K", "2026-02-02"),
        ("10-Q", "2026-11-02"),
        ("8-K", "2026-02-01"),
    ]
    assert "/data/2/" in filings[0].folder_url


def test_report_filed_under_both_companies_counts_once(tmp_path):
    sec = FakeSec()
    shared = ("10-Q", "2026-08-02", "")
    for cik, rows in {1: [shared], 2: [shared, ("10-Q", "2026-05-02", "")]}.items():
        listing = {"name": "Triple A Inc.", "filings": {"recent": columns(*rows), "files": []}}
        sec.pages[sec.listing(cik)] = json.dumps(listing)
    filings = provider(tmp_path, sec, {"AAA": [2]}).list_filings(
        "AAA", date(2026, 11, 30), {"10-Q": 2}
    )
    assert listed(filings) == [("10-Q", "2026-08-02"), ("10-Q", "2026-05-02")]


def test_lists_are_cached_for_past_dates_and_refreshed_for_new_ones(tmp_path):
    sec = FakeSec()
    provider(tmp_path, sec).list_filings("AAA", date(2026, 11, 30), COUNTS)
    calls = len(sec.calls)
    later = datetime(2026, 12, 2, 12, 0, tzinfo=NEW_YORK)
    provider(tmp_path, sec, now=later).list_filings("AAA", date(2026, 11, 30), COUNTS)
    assert len(sec.calls) == calls
    provider(tmp_path, sec, now=later).list_filings("AAA", date(2026, 12, 1), COUNTS)
    assert len(sec.calls) == 2 * calls


def test_press_release_exhibits_are_found_and_cached(tmp_path):
    sec = FakeSec()
    filings = provider(tmp_path, sec).list_filings("AAA", date(2026, 11, 30), {"8-K": 1})
    folder = filings[0].folder_url
    sec.pages[f"{folder}{filings[0].accession}-index.html"] = """<table class="tableFile">
      <tr><td>1</td><td>8-K</td><td>main.htm iXBRL</td><td>8-K</td><td>9</td></tr>
      <tr><td>2</td><td>Release</td><td>release.htm</td><td>EX-99.1</td><td>9</td></tr>
      <tr><td>3</td><td>Chart</td><td>chart.jpg</td><td>EX-99.2</td><td>9</td></tr></table>"""
    sec.pages[f"{folder}release.htm"] = "<p>Record quarter</p>"
    for _ in range(2):
        documents = provider(tmp_path, sec).get_documents(filings[0])
        assert [document.url for document in documents] == [f"{folder}release.htm"]
    assert sec.calls.count(f"{folder}release.htm") == 1


def test_unknown_and_invalid_tickers_are_refused(tmp_path):
    for ticker, message in (("BBB", "does not list"), ("../AAA", "valid ticker")):
        with pytest.raises(FilingsDataError, match=message):
            provider(tmp_path, FakeSec()).list_filings(ticker, date(2026, 11, 30), COUNTS)
