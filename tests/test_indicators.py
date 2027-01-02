"""Expected values are worked out by hand in the comments."""

from datetime import date

import pandas as pd
import pytest

from stock_agents.analysis import indicators


def series(values: list[float]) -> pd.Series:
    return pd.Series(values, dtype=float)


def test_sma():
    assert indicators.sma(series([1, 2, 3, 4, 5]), 3) == 4
    assert indicators.sma(series([1, 2]), 3) is None


def test_momentum_ignores_the_last_month():
    # 126 trading days ago: 100. 21 days ago: 120. Today's 500 must not matter.
    close = [100.0] + [110.0] * 104 + [120.0] + [500.0] * 21
    assert indicators.momentum(series(close)) == pytest.approx(0.20)
    assert indicators.momentum(series(close[1:])) is None


def test_momentum_period_names_the_two_days_it_compares():
    # 127 weekdays ending on Friday 28 June 2024: the first is day 126 back, the second day 21 back.
    days = pd.bdate_range(end="2024-06-28", periods=127)
    close = pd.Series(100.0, index=days)
    assert indicators.momentum_period(close) == (date(2024, 1, 4), date(2024, 5, 30))
    assert indicators.momentum_period(close.iloc[1:]) is None


def test_macd_histogram_after_a_jump():
    # Flat, then +351. Averages move by 2/13 and 2/27 of it: 54 - 26 = 28.
    # The signal line moves by 2/10 of that, 5.6, so the histogram is 22.4.
    assert indicators.macd_histogram(series([1000] * 40 + [1351])) == pytest.approx(22.4)
    assert indicators.macd_histogram(series([1000] * 33)) is None


def test_rsi_uses_wilders_smoothing():
    # 14 changes: ten of +1 and four of -1, so RSI = 100 * 10 / 14.
    close = [100, *range(101, 111), 109, 108, 107, 106]
    assert indicators.rsi(series(close)) == pytest.approx(100 * 10 / 14)
    # Then -3: gain = 10/14 * 13 / 14 and loss = (4/14 * 13 + 3) / 14, a ratio of 130 to 94.
    assert indicators.rsi(series([*close, 103])) == pytest.approx(100 * 130 / 224)


def test_rsi_limits():
    assert indicators.rsi(series(list(range(1, 20)))) == 100
    assert indicators.rsi(series([5] * 20)) is None
    assert indicators.rsi(series([1] * 14)) is None


def test_obv_slope():
    volume = series([100] * 21)
    assert indicators.obv_slope(series(list(range(21))), volume) == pytest.approx(100)
    assert indicators.obv_slope(series(list(range(21, 0, -1))), volume) == pytest.approx(-100)
    assert indicators.obv_slope(series([5] * 21), volume) == 0
    assert indicators.obv_slope(series([1] * 20), volume.iloc[:20]) is None
    # Only the last day rises, with volume 70: slope = 9.5 * 70 / 665 = 1.
    assert indicators.obv_slope(series([5] * 20 + [6]), series([70] * 21)) == pytest.approx(1)
