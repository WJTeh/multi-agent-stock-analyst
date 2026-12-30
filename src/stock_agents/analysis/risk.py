"""Risk warnings. They inform the reader and never change the score."""

import math
from datetime import date, timedelta

import pandas as pd

from stock_agents.config import RiskConfig
from stock_agents.schemas import AnalystReport

TRADING_DAYS = 252  # in a year
# Companies report in the same week each year: 52 weeks later is the same weekday.
YEAR = timedelta(weeks=52)
# Most real dates are within 7 days of the estimate.
LATE = timedelta(days=7)
SAME_RELEASE = timedelta(days=14)


def volatility(close: pd.Series, days: int) -> float | None:
    """How much daily returns vary, as a yearly figure. `close` comes from `adjust_prices`."""
    returns = close.pct_change().iloc[1:]
    if len(returns) < days:
        return None
    return float(returns.iloc[-days:].std() * math.sqrt(TRADING_DAYS))


def next_earnings(releases: list[date], as_of: date) -> date | None:
    """Estimate the next earnings release: one from the past year, moved a year ahead.

    An estimate stays open for a week after its date, in case the company reports late.
    """
    known = [day for day in releases if day <= as_of]
    expected = [day + YEAR for day in known if day + YEAR >= as_of - LATE]
    still_open = [
        day for day in expected if not any(abs(day - other) <= SAME_RELEASE for other in known)
    ]
    return min(still_open, default=None)


def volatility_flags(value: float | None, config: RiskConfig) -> list[str]:
    if value is None:
        return [f"Volatility unknown: fewer than {config.volatility_days} daily returns."]
    if value <= config.high_volatility:
        return []
    return [
        f"High volatility: {value:.0%} a year over the last {config.volatility_days} trading days."
    ]


def earnings_flags(releases: list[date], as_of: date, config: RiskConfig) -> list[str]:
    day = next_earnings(releases, as_of)
    if day is None:
        return ["Next earnings date unknown: no release from about a year ago to estimate it from."]
    if day > as_of + timedelta(days=config.earnings_days):
        return []
    return [f"Earnings release expected around {day} (estimated from past releases)."]


def coverage_flags(reports: list[AnalystReport], config: RiskConfig) -> list[str]:
    flags = []
    for report in sorted(reports, key=lambda report: report.analyst):
        name = f"{report.analyst.capitalize()} analysis"
        if report.status == "failed":
            flags.append(f"{name} failed and is not in the score.")
        elif report.score is None or not report.confidence:
            flags.append(f"{name} has no usable score and does not count.")
        elif report.confidence < config.low_confidence:
            flags.append(f"{name} has low confidence: {report.confidence:.2f}.")
    return flags
