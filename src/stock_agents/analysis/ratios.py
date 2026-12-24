"""Financial ratios from the quarterly table of `build_quarters`.

A ratio is None if any number it needs is missing. "Trailing" means the sum of the last
four quarters. Prices here are as traded, not adjusted.
"""

import pandas as pd

from stock_agents.analysis.quarters import QUARTER_DAYS

YEAR = 4  # quarters


def trailing_sum(quarters: pd.DataFrame, column: str, years_ago: int = 0) -> float | None:
    """Sum of four quarters in a row, or None if one of them is missing."""
    end = len(quarters) - YEAR * years_ago
    if end < YEAR:
        return None
    # When looking back, the quarters in between must be complete too, or it is not a year.
    ends = quarters.index[end - YEAR :]
    gaps = (ends[1:] - ends[:-1]).days
    values = quarters[column].iloc[end - YEAR : end]
    if values.isna().any() or not all(gap in QUARTER_DAYS for gap in gaps):
        return None
    return float(values.sum())


def revenue_growth(quarters: pd.DataFrame) -> float | None:
    now = trailing_sum(quarters, "revenue")
    before = trailing_sum(quarters, "revenue", years_ago=1)
    if now is None or before is None or before <= 0:
        return None
    return now / before - 1


def margin_change(quarters: pd.DataFrame) -> float | None:
    """Change in trailing net margin from a year ago. 0.01 is one percentage point."""
    now, before = _net_margin(quarters, 0), _net_margin(quarters, 1)
    return None if now is None or before is None else now - before


def _net_margin(quarters: pd.DataFrame, years_ago: int) -> float | None:
    income = trailing_sum(quarters, "net_income", years_ago)
    revenue = trailing_sum(quarters, "revenue", years_ago)
    if income is None or revenue is None or revenue <= 0:
        return None
    return income / revenue


def return_on_equity(quarters: pd.DataFrame) -> float | None:
    income, equity = trailing_sum(quarters, "net_income"), _latest(quarters, "equity")
    if income is None or equity is None or equity <= 0:
        return None
    return income / equity


def debt_to_equity(quarters: pd.DataFrame) -> float | None:
    debt, equity = _latest(quarters, "debt"), _latest(quarters, "equity")
    if debt is None or equity is None or equity <= 0:
        return None
    return debt / equity


def market_cap(quarters: pd.DataFrame, traded: pd.DataFrame) -> float | None:
    """Last traded price times shares, counting splits since the share count was filed."""
    shares = _latest(quarters, "shares")
    if shares is None:
        return None
    filed = pd.Timestamp(quarters["shares_filed"].iloc[-1])
    splits = traded.loc[traded.index > filed, "split"].prod()
    return float(traded["close"].iloc[-1] * shares * splits)


def fcf_yield(quarters: pd.DataFrame, traded: pd.DataFrame) -> float | None:
    """Trailing operating cash flow minus capital spending, divided by market value."""
    cash = trailing_sum(quarters, "operating_cash_flow")
    capex = trailing_sum(quarters, "capex")
    value = market_cap(quarters, traded)
    if cash is None or capex is None or value is None:
        return None
    return (cash - capex) / value


def price_to_earnings(quarters: pd.DataFrame, traded: pd.DataFrame) -> float | None:
    income, value = trailing_sum(quarters, "net_income"), market_cap(quarters, traded)
    if income is None or income <= 0 or value is None:
        return None
    return value / income


def pe_to_median(current: float | None, history: list[float], min_months: int) -> float | None:
    """Today's P/E divided by the median of past month-end P/Es."""
    if current is None or len(history) < min_months:
        return None
    return current / float(pd.Series(history).median())


def _latest(quarters: pd.DataFrame, column: str) -> float | None:
    value = quarters[column].iloc[-1]
    return None if pd.isna(value) else float(value)
