import json
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from stock_agents.analysis.quarters import Fact, build_quarters
from stock_agents.data import sec
from stock_agents.data.common import NEW_YORK
from stock_agents.data.fundamentals import (
    FACTS_URL,
    FundamentalsDataError,
    SecFundamentalsProvider,
)
from stock_agents.data.sec import TICKERS_URL, SecClient

NOW = datetime(2025, 6, 2, 12, 0, tzinfo=NEW_YORK)
Q1, Q2, Q3, Q4 = "2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"
JAN1 = "2024-01-01"


def fact(tag: str, start: str | None, end: str, value: float, filed: str) -> Fact:
    return Fact(
        tag,
        date.fromisoformat(start) if start else None,
        date.fromisoformat(end),
        value,
        date.fromisoformat(filed),
    )


def revenue_2024(tag: str = "Revenues") -> list[Fact]:
    """Quarters of 10, 20 and 30, nine months of 60, and a full year of 100."""
    return [
        fact(tag, JAN1, Q1, 10, "2024-04-20"),
        fact(tag, "2024-04-01", Q2, 20, "2024-07-20"),
        fact(tag, "2024-07-01", Q3, 30, "2024-10-20"),
        fact(tag, JAN1, Q3, 60, "2024-10-20"),
        fact(tag, JAN1, Q4, 100, "2025-02-10"),
    ]


def column(facts: list[Fact], name: str) -> dict[str, float]:
    values = build_quarters(facts)[name].dropna()
    return {str(end.date()): value for end, value in values.items()}


def test_q4_is_full_year_minus_nine_months():
    assert column(revenue_2024(), "revenue") == {Q1: 10, Q2: 20, Q3: 30, Q4: 40}


def test_cash_flow_quarters_come_from_year_to_date_totals():
    tag = "NetCashProvidedByUsedInOperatingActivities"
    totals = [
        fact(tag, JAN1, Q1, 5, "2024-04-20"),
        fact(tag, JAN1, Q2, 12, "2024-07-20"),
        fact(tag, JAN1, Q3, 9, "2024-10-20"),
        fact(tag, JAN1, Q4, 20, "2025-02-10"),
    ]
    assert column(revenue_2024() + totals, "operating_cash_flow") == {Q1: 5, Q2: 7, Q3: -3, Q4: 11}


def test_q4_stays_missing_without_nine_months():
    facts = [f for f in revenue_2024() if (f.end - f.start).days not in range(250, 290)]
    assert column(facts, "revenue") == {Q1: 10, Q2: 20, Q3: 30}


def test_fallback_tags_fill_gaps_in_order():
    old_tag = revenue_2024("SalesRevenueNet")
    new_tag = [fact("Revenues", "2024-07-01", Q3, 33, "2024-10-20")]
    # Q4 comes from the old tag's own totals, because one tag can supply both.
    assert column(old_tag + new_tag, "revenue") == {Q1: 10, Q2: 20, Q3: 33, Q4: 40}


def test_q4_works_when_the_full_year_has_a_different_tag():
    facts = revenue_2024("RevenueFromContractWithCustomerExcludingAssessedTax")
    full_year = fact("Revenues", JAN1, Q4, 100, "2025-02-10")
    assert column([*facts[:-1], full_year], "revenue") == {Q1: 10, Q2: 20, Q3: 30, Q4: 40}


def test_restated_quarter_uses_the_latest_filing():
    restated = fact("Revenues", JAN1, Q1, 11, "2025-04-20")
    assert column([restated, *revenue_2024()], "revenue")[Q1] == 11


def test_restating_only_nine_months_does_not_change_q4():
    restated = fact("Revenues", JAN1, Q3, 70, "2025-10-20")
    assert column([*revenue_2024(), restated], "revenue")[Q4] == 40


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        ({"LongTermDebtNoncurrent": 50, "DebtCurrent": 9, "LongTermDebtCurrent": 4}, 59),
        ({"LongTermDebtNoncurrent": 50, "LongTermDebtCurrent": 4, "CommercialPaper": 3}, 57),
        ({"LongTermDebtNoncurrent": 50, "ShortTermBorrowings": 5, "CommercialPaper": 3}, 55),
        ({"LongTermDebtAndCapitalLeaseObligations": 60}, 60),
        ({"CommercialPaper": 3}, None),
    ],
)
def test_total_debt(parts, expected):
    facts = [fact(tag, None, Q1, value, "2024-04-20") for tag, value in parts.items()]
    assert column(revenue_2024() + facts, "debt").get(Q1) == expected


def test_cover_page_shares_belong_to_the_quarter_before():
    cover = fact("EntityCommonStockSharesOutstanding", None, "2024-04-15", 1000, "2024-04-20")
    table = build_quarters([*revenue_2024(), cover])
    assert table.loc[Q1, "shares"] == 1000
    assert table.loc[Q1, "shares_filed"] == date(2024, 4, 20)
    assert table["shares"].notna().sum() == 1


# --- provider ---


def document(facts: list[Fact]) -> dict:
    tags: dict = {}
    for f in facts:
        entry = {"end": str(f.end), "val": f.value, "filed": str(f.filed)}
        if f.start:
            entry["start"] = str(f.start)
        tags.setdefault(f.tag, {"units": {"USD": []}})["units"]["USD"].append(entry)
    return {"facts": {"us-gaap": tags}}


class FakeSec:
    def __init__(self, documents: dict[int, dict]) -> None:
        self.responses = {FACTS_URL.format(cik=cik): doc for cik, doc in documents.items()}
        self.responses[TICKERS_URL] = {"0": {"ticker": "AAA", "cik_str": 1}}
        self.calls: list[str] = []

    def __call__(self, url: str) -> dict:
        self.calls.append(url)
        return self.responses[url]


def provider(tmp_path, sec, now=NOW, predecessors=None) -> SecFundamentalsProvider:
    return SecFundamentalsProvider(tmp_path, predecessors or {}, get_json=sec, now=lambda: now)


def test_facts_filed_after_as_of_never_appear(tmp_path):
    restated = fact("Revenues", JAN1, Q1, 11, "2025-04-20")
    prices = provider(tmp_path, FakeSec({1: document([*revenue_2024(), restated])}))
    day_before = prices.get_fundamentals("AAA", date(2025, 2, 9))
    assert day_before.index.max() == pd.Timestamp(Q3)
    day_filed = prices.get_fundamentals("AAA", date(2025, 2, 10))
    assert day_filed.index.max() == pd.Timestamp(Q4)
    assert day_filed.loc[Q1, "revenue"] == 10  # the restatement is not public yet
    assert prices.get_fundamentals("AAA", date(2025, 4, 20)).loc[Q1, "revenue"] == 11


def test_predecessor_company_fills_in_older_quarters(tmp_path):
    facts = revenue_2024()
    sec = FakeSec({1: document(facts[2:]), 2: document(facts[:2])})
    table = provider(tmp_path, sec, predecessors={"AAA": [2]}).get_fundamentals("AAA", NOW.date())
    assert table["revenue"].tolist() == [10, 20, 30, 40]


def test_cache_is_reused_for_past_dates_and_refreshed_for_new_ones(tmp_path):
    sec = FakeSec({1: document(revenue_2024())})
    provider(tmp_path, sec).get_fundamentals("AAA", NOW.date())
    provider(tmp_path, sec, now=NOW + timedelta(minutes=30)).get_fundamentals("AAA", NOW.date())
    provider(tmp_path, sec, now=NOW + timedelta(days=9)).get_fundamentals("AAA", date(2025, 6, 1))
    assert len(sec.calls) == 2  # one ticker list and one facts file
    # A filing could have arrived later on the day of the download.
    provider(tmp_path, sec, now=NOW + timedelta(hours=5)).get_fundamentals("AAA", NOW.date())
    assert len(sec.calls) == 4
    assert len(list((tmp_path / "fundamentals").iterdir())) == 1


def test_missing_financials_raise(tmp_path):
    prices = provider(tmp_path, FakeSec({1: document(revenue_2024())}))
    with pytest.raises(FundamentalsDataError, match="filed by"):
        prices.get_fundamentals("AAA", date(2024, 1, 1))
    with pytest.raises(FundamentalsDataError, match="does not list"):
        prices.get_fundamentals("ZZZ", NOW.date())
    with pytest.raises(FundamentalsDataError, match="valid ticker"):
        prices.get_fundamentals("../A", NOW.date())


def test_request_without_user_agent_is_refused(monkeypatch):
    monkeypatch.setattr(sec, "load_dotenv", lambda *args: None)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(FundamentalsDataError, match="SEC_USER_AGENT"):
        SecClient(FundamentalsDataError).get_json("https://data.sec.gov/never-called")


def test_cache_does_not_contain_the_contact_details(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "Jane Doe jane@example.com")
    provider(tmp_path, FakeSec({1: document(revenue_2024())})).get_fundamentals("AAA", NOW.date())
    (cached,) = (tmp_path / "fundamentals").iterdir()
    assert "jane" not in cached.read_text().lower()
    assert len(json.loads(cached.read_text())) == 5
