"""Turn indicators and ratios into scores from -1 to 1. See SPEC.md section 4."""

from datetime import date

import pandas as pd
from pydantic import BaseModel, ConfigDict

from stock_agents.analysis import indicators, ratios
from stock_agents.config import Band, FinancialConfig, ScoringConfig, TechnicalConfig
from stock_agents.schemas import AnalystReport, Recommendation


class Signal(BaseModel):
    """One scored metric. `points` is -1, 0 or 1, or None if it could not be calculated."""

    model_config = ConfigDict(frozen=True)

    name: str
    values: dict[str, float | None]  # the numbers behind the points
    points: int | None
    weight: float
    period: tuple[date, date] | None = None  # for a change between two days


class Score(BaseModel):
    model_config = ConfigDict(frozen=True)

    score: float | None  # -1 to 1, or None if no signal could be calculated
    confidence: float  # share of the total weight that could be calculated
    signals: list[Signal]


def band_points(value: float | None, band: Band) -> int | None:
    if value is None:
        return None
    direction = 1 if band.good > band.bad else -1
    if (value - band.good) * direction > 0:
        return 1
    return -1 if (value - band.bad) * direction < 0 else 0


def sign_points(value: float | None) -> int | None:
    return None if value is None else (value > 0) - (value < 0)


def trend_points(close: float, short: float | None, long: float | None) -> int | None:
    if short is None or long is None:
        return None
    return (close > short > long) - (close < short < long)


def combine_signals(signals: list[Signal]) -> Score:
    """Weighted average of the available signals. Missing ones lower the confidence."""
    available = [(s.points, s.weight) for s in signals if s.points is not None]
    weight = sum(w for _, w in available)
    return Score(
        score=sum(p * w for p, w in available) / weight if weight else None,
        confidence=weight / sum(s.weight for s in signals),
        signals=signals,
    )


def score_technical(adjusted: pd.DataFrame, config: TechnicalConfig) -> Score:
    """`adjusted` comes from `adjust_prices` and ends on the analysis date."""
    close, weights = adjusted["close"], config.weights
    last = float(close.iloc[-1])
    short = indicators.sma(close, indicators.SMA_SHORT)
    long = indicators.sma(close, indicators.SMA_LONG)
    momentum = indicators.momentum(close)
    macd = indicators.macd_histogram(close)
    rsi = indicators.rsi(close)
    obv = indicators.obv_slope(close, adjusted["volume"])
    return combine_signals(
        [
            Signal(
                name="trend",
                values={"close": last, "sma50": short, "sma200": long},
                points=trend_points(last, short, long),
                weight=weights.trend,
            ),
            Signal(
                name="momentum",
                values={"momentum": momentum},
                points=band_points(momentum, config.momentum),
                weight=weights.momentum,
                period=indicators.momentum_period(close),
            ),
            _signal("macd", macd, sign_points(macd), weights.macd),
            _signal("rsi", rsi, band_points(rsi, config.rsi), weights.rsi),
            _signal("obv", obv, sign_points(obv), weights.obv),
        ]
    )


def score_financial(
    quarters: pd.DataFrame,
    traded: pd.DataFrame,
    pe_history: list[float],
    config: ScoringConfig,
) -> Score:
    """`pe_history` holds past month-end P/Es, each from what was public at the time."""
    pe = ratios.price_to_earnings(quarters, traded)
    values = {
        "revenue_growth": ratios.revenue_growth(quarters),
        "margin_change": ratios.margin_change(quarters),
        "return_on_equity": ratios.return_on_equity(quarters),
        "debt_to_equity": ratios.debt_to_equity(quarters),
        "fcf_yield": ratios.fcf_yield(quarters, traded),
        "pe_to_median": ratios.pe_to_median(pe, pe_history, config.pe_min_months),
    }
    weight = 1 / len(FinancialConfig.model_fields)
    return combine_signals(
        [
            _signal(name, value, band_points(value, getattr(config.financial, name)), weight)
            for name, value in values.items()
        ]
    )


def _signal(name: str, value: float | None, points: int | None, weight: float) -> Signal:
    return Signal(name=name, values={name: value}, points=points, weight=weight)


def combine_analysts(reports: list[AnalystReport], config: ScoringConfig) -> float | None:
    """Average of the analysts' scores, weighted by importance and confidence.

    None if too few analysts have a usable score. A failed analyst has none, and neither does one
    with zero confidence, such as sentiment in a period without relevant news.
    """
    usable = [
        (getattr(config.analyst_weights, r.analyst) * r.confidence, r.score)
        for r in reports
        if r.status == "ok" and r.score is not None and r.confidence
    ]
    if len(usable) < config.min_analysts:
        return None
    return sum(weight * score for weight, score in usable) / sum(weight for weight, _ in usable)


def clip(value: float, limit: float) -> float:
    """Keep `value` within +/-`limit`. Rounding removes float noise, as in 0.1 + 0.15 < 0.25."""
    return round(max(-limit, min(limit, value)), 9)


def recommend(final_score: float, config: ScoringConfig) -> Recommendation:
    if final_score >= config.buy_from:
        return "BUY"
    return "SELL" if final_score <= config.sell_from else "HOLD"
