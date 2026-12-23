"""Build a quarterly table from the facts a company has filed with the SEC."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

import pandas as pd

# Companies use different XBRL tags for the same item, and change them over time.
# For each quarter the first tag in the list that has a value is used.
FLOW_TAGS = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
    ],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "operating_cash_flow": [
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
}
EQUITY_TAGS = [
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
]
# Total debt = long-term part + current part. `DebtCurrent` is the whole current part.
# Otherwise it is long-term debt due within a year plus short-term borrowing.
LONG_TERM_DEBT_TAGS = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"]
CURRENT_DEBT_TAGS = ["DebtCurrent"]
DEBT_DUE_TAGS = [
    "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligationsCurrent",
    "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",
]
SHORT_TERM_DEBT_TAGS = [
    "ShortTermBorrowings",
    "NotesAndLoansPayableCurrent",
    "NotesAndLoansPayable",
    "CommercialPaper",
]
# The filing's cover page, then the balance sheet for companies with several share classes.
SHARES_TAGS = ["EntityCommonStockSharesOutstanding", "CommonStockSharesOutstanding"]

ALL_TAGS = frozenset(
    [tag for tags in FLOW_TAGS.values() for tag in tags]
    + EQUITY_TAGS
    + LONG_TERM_DEBT_TAGS
    + CURRENT_DEBT_TAGS
    + DEBT_DUE_TAGS
    + SHORT_TERM_DEBT_TAGS
    + SHARES_TAGS
)

COLUMNS = [*FLOW_TAGS, "equity", "debt", "shares", "shares_filed"]

# A quarter is 13 weeks, or 14 in some 53-week years.
QUARTER_DAYS = range(80, 101)


@dataclass(frozen=True)
class Fact:
    tag: str
    start: date | None  # None for values at a point in time, such as equity
    end: date
    value: float
    filed: date


def build_quarters(facts: Iterable[Fact]) -> pd.DataFrame:
    """One row per fiscal quarter, indexed by its end date, with `COLUMNS`.

    Values that were not reported are missing (NaN). `shares_filed` says when the share
    count was filed, so it can be corrected for later splits. Pass only facts that were
    public on the analysis date.
    """
    by_tag: dict[str, list[Fact]] = {}
    for fact in sorted(facts, key=lambda fact: fact.filed):  # later filings overwrite earlier
        by_tag.setdefault(fact.tag, []).append(fact)

    flows = {
        name: _first_available(
            [_quarterly_flow(by_tag.get(tag, [])) for tag in tags]
            # Last resort: some companies tag the full year differently from the nine months.
            + [_quarterly_flow(_merge_tags(by_tag, tags))]
        )
        for name, tags in FLOW_TAGS.items()
    }
    table = pd.DataFrame(flows, columns=list(FLOW_TAGS), dtype=float)
    table = table.dropna(subset=["revenue", "net_income"], how="all").sort_index()
    table["equity"] = pd.Series(_balance(by_tag, EQUITY_TAGS), dtype=float)
    table["debt"] = pd.Series(_total_debt(by_tag), dtype=float)
    shares = _shares_by_quarter(by_tag, list(table.index))
    table["shares"] = pd.Series({end: fact.value for end, fact in shares.items()}, dtype=float)
    table["shares_filed"] = pd.Series(
        {end: fact.filed for end, fact in shares.items()}, dtype=object
    )
    table.index = pd.DatetimeIndex(table.index, name="quarter_end")
    return table[COLUMNS]


def _first_available(options: list[dict[date, float]]) -> dict[date, float]:
    merged: dict[date, float] = {}
    for option in options:
        merged = option | merged
    return merged


def _merge_tags(by_tag: dict[str, list[Fact]], tags: list[str]) -> list[Fact]:
    """For each period, the facts of the first tag that reports it, oldest filing first."""
    chosen: dict[tuple[date | None, date], str] = {}
    for tag in tags:
        for fact in by_tag.get(tag, []):
            chosen.setdefault((fact.start, fact.end), tag)
    merged = [
        fact
        for tag in tags
        for fact in by_tag.get(tag, [])
        if chosen[(fact.start, fact.end)] == tag
    ]
    return sorted(merged, key=lambda fact: fact.filed)


def _quarterly_flow(facts: list[Fact]) -> dict[date, float]:
    """Quarterly values of one tag, from quarters and year-to-date totals.

    Q4 is rarely reported, and 10-Qs give cash flow only as a year-to-date total. Those
    quarters are the difference between two totals that start on the same day.
    """
    reported: dict[date, float] = {}
    totals: dict[tuple[date, date], list[Fact]] = {}
    for fact in facts:
        if fact.start is None:
            continue
        if (fact.end - fact.start).days in QUARTER_DAYS:
            reported[fact.end] = fact.value
        totals.setdefault((fact.start, fact.end), []).append(fact)

    derived: dict[date, float] = {}
    for (start, end), versions in totals.items():
        longer = versions[-1]
        for (other_start, other_end), other_versions in totals.items():
            if other_start != start or (end - other_end).days not in QUARTER_DAYS:
                continue
            # Compare totals known at the same time, so a restatement of only one of them
            # does not end up in this quarter.
            known = [fact for fact in other_versions if fact.filed <= longer.filed]
            if known:
                derived[end] = longer.value - known[-1].value
    return derived | reported


def _balance(by_tag: dict[str, list[Fact]], tags: list[str]) -> dict[date, float]:
    return _first_available(
        [{fact.end: fact.value for fact in by_tag.get(tag, [])} for tag in tags]
    )


def _total_debt(by_tag: dict[str, list[Fact]]) -> dict[date, float]:
    """Unknown without a long-term value. Companies leave out current lines that are zero."""
    current = _balance(by_tag, CURRENT_DEBT_TAGS)
    due = _balance(by_tag, DEBT_DUE_TAGS)
    short_term = _balance(by_tag, SHORT_TERM_DEBT_TAGS)
    return {
        end: value + current.get(end, due.get(end, 0.0) + short_term.get(end, 0.0))
        for end, value in _balance(by_tag, LONG_TERM_DEBT_TAGS).items()
    }


def _shares_by_quarter(by_tag: dict[str, list[Fact]], quarter_ends: list[date]) -> dict[date, Fact]:
    """Cover pages are dated a few weeks after the quarter they belong to."""
    result: dict[date, Fact] = {}
    for tag in SHARES_TAGS:
        found: dict[date, Fact] = {}
        for fact in by_tag.get(tag, []):
            ended = [end for end in quarter_ends if 0 <= (fact.end - end).days < QUARTER_DAYS.start]
            if ended and fact.value > 0:
                found[max(ended)] = fact
        result = found | result
    return result
