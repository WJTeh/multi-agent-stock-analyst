from datetime import date

import pandas as pd
import pytest
from pydantic import ValidationError

from stock_agents.analysis.scoring import (
    Signal,
    band_points,
    combine_signals,
    score_financial,
    score_technical,
    trend_points,
)
from stock_agents.config import Band, Config
from stock_agents.data.fundamentals import FundamentalsDataError
from stock_agents.scores import format_score, pe_history


@pytest.fixture
def scoring(raw_config):
    return Config.model_validate(raw_config).scoring


def signal(points: int | None, weight: float) -> Signal:
    return Signal(name="x", values={"x": None}, points=points, weight=weight)


@pytest.mark.parametrize(
    ("value", "points"), [(0.11, 1), (0.10, 0), (0.05, 0), (0.0, 0), (-0.01, -1), (None, None)]
)
def test_higher_is_better(value, points):
    assert band_points(value, Band(good=0.10, bad=0.0)) == points


@pytest.mark.parametrize(("value", "points"), [(29, 1), (30, 0), (70, 0), (71, -1)])
def test_lower_is_better(value, points):
    assert band_points(value, Band(good=30, bad=70)) == points


def test_trend_needs_all_three_in_order():
    assert trend_points(3, 2, 1) == 1
    assert trend_points(1, 2, 3) == -1
    assert trend_points(2, 3, 1) == 0
    assert trend_points(3, 2, None) is None


def test_missing_signals_lower_confidence_but_not_the_score():
    # (0.35 - 0.15) / (0.35 + 0.15) = 0.4, with half of the weight available.
    result = combine_signals([signal(1, 0.35), signal(-1, 0.15), signal(None, 0.5)])
    assert result.score == pytest.approx(0.4)
    assert result.confidence == pytest.approx(0.5)


def test_no_signals_gives_no_score():
    result = combine_signals([signal(None, 1.0)])
    assert (result.score, result.confidence) == (None, 0)


def rising_prices(days: int) -> pd.DataFrame:
    close = [100 * 1.002**day for day in range(days)]
    index = pd.bdate_range("2023-01-02", periods=days)
    return pd.DataFrame({"close": close, "volume": 100.0}, index=index)


def test_technical_score_of_a_steady_rise(scoring):
    # Trend, momentum, MACD and OBV are +1. RSI is 100, so -1: 0.85 - 0.15 = 0.70.
    result = score_technical(rising_prices(250), scoring.technical)
    assert [s.points for s in result.signals] == [1, 1, 1, -1, 1]
    assert result.score == pytest.approx(0.70)
    assert result.confidence == pytest.approx(1)


def test_technical_score_with_a_short_history(scoring):
    # 60 days allow only MACD, RSI and OBV: 0.40 of the weight.
    result = score_technical(rising_prices(60), scoring.technical)
    assert [s.points for s in result.signals] == [None, None, 1, -1, 1]
    assert result.confidence == pytest.approx(0.40)
    assert result.score == pytest.approx(0.25)  # (0.15 - 0.15 + 0.10) / 0.40


def quarterly(net_income: float) -> pd.DataFrame:
    """Flat revenue of 100 a quarter; free cash flow of 40 a year; one share."""
    return pd.DataFrame(
        {
            "revenue": 100.0,
            "net_income": net_income,
            "operating_cash_flow": 15.0,
            "capex": 5.0,
            "equity": 200.0,
            "debt": float("nan"),
            "shares": 1.0,
            "shares_filed": date(2023, 1, 1),
        },
        index=pd.date_range("2021-03-31", periods=8, freq="QE"),
    )


def flat_prices(start: str, end: str) -> pd.DataFrame:
    return pd.DataFrame({"close": 1000.0, "split": 1.0}, index=pd.bdate_range(start, end))


def test_financial_score(scoring):
    # Growth 0% and margin change 0: 0. ROE 40/200 = 20%: +1. No debt figure: missing.
    # FCF yield 40/1000 = 4%: 0. P/E 25 against a median of 50: +1. Score 2 / 5.
    result = score_financial(
        quarterly(10), flat_prices("2023-01-02", "2023-02-01"), [50.0] * 36, scoring
    )
    assert [s.points for s in result.signals] == [0, 0, 1, None, 0, 1]
    assert result.score == pytest.approx(0.4)
    assert result.confidence == pytest.approx(5 / 6)
    assert "missing" in format_score("financial", result)


class FakeFundamentals:
    """Earnings double on 15 February 2023. Nothing was filed before 2023."""

    def __init__(self) -> None:
        self.dates: list[date] = []

    def get_fundamentals(self, ticker: str, as_of: date) -> pd.DataFrame:
        self.dates.append(as_of)
        if as_of < date(2023, 1, 1):
            raise FundamentalsDataError("nothing filed")
        return quarterly(10 if as_of < date(2023, 2, 15) else 20)


def test_pe_history_uses_only_what_was_known_each_month():
    fake = FakeFundamentals()
    as_of = date(2023, 4, 14)
    history = pe_history("AAA", flat_prices("2022-12-01", "2023-04-14"), as_of, fake, months=60)
    assert history == [25.0, 12.5, 12.5]  # January, February, March
    assert fake.dates[-1] == date(2023, 3, 31)  # the unfinished month is left out
    recent = pe_history("AAA", flat_prices("2022-12-01", "2023-04-14"), as_of, fake, months=2)
    assert recent == [12.5, 12.5]


def test_bad_scoring_config_is_rejected(raw_config):
    raw_config["scoring"]["technical"]["weights"]["trend"] = 0.5
    with pytest.raises(ValidationError, match="sum to 1"):
        Config.model_validate(raw_config)
