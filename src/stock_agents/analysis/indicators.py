"""Technical indicators from daily prices adjusted with `adjust_prices`.

Each function returns the value on the last day, or None if there is too little history.
"""

from datetime import date

import numpy as np
import pandas as pd

MONTH = 21  # trading days
SMA_SHORT, SMA_LONG = 50, 200
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
RSI_DAYS = 14
OBV_DAYS = 20


def sma(close: pd.Series, days: int) -> float | None:
    return float(close.iloc[-days:].mean()) if len(close) >= days else None


def momentum(close: pd.Series) -> float | None:
    """Return from six months ago to one month ago. The last month is skipped because
    very recent moves tend to reverse."""
    if len(close) <= 6 * MONTH:
        return None
    return float(close.iloc[-1 - MONTH] / close.iloc[-1 - 6 * MONTH] - 1)


def momentum_period(close: pd.Series) -> tuple[date, date] | None:
    """The two days that `momentum` compares, so that a report can name them."""
    if len(close) <= 6 * MONTH:
        return None
    return close.index[-1 - 6 * MONTH].date(), close.index[-1 - MONTH].date()


def macd_histogram(close: pd.Series) -> float | None:
    if len(close) < MACD_SLOW + MACD_SIGNAL - 1:
        return None
    fast = close.ewm(span=MACD_FAST, adjust=False).mean()
    slow = close.ewm(span=MACD_SLOW, adjust=False).mean()
    macd = fast - slow
    signal = macd.ewm(span=MACD_SIGNAL, adjust=False).mean()
    return float(macd.iloc[-1] - signal.iloc[-1])


def rsi(close: pd.Series) -> float | None:
    """Wilder's RSI: the first average is a simple mean, later ones are smoothed."""
    changes = close.diff().iloc[1:].to_numpy()
    if len(changes) < RSI_DAYS:
        return None
    gains, losses = np.maximum(changes, 0), np.maximum(-changes, 0)
    gain, loss = gains[:RSI_DAYS].mean(), losses[:RSI_DAYS].mean()
    for up, down in zip(gains[RSI_DAYS:], losses[RSI_DAYS:], strict=True):
        gain += (up - gain) / RSI_DAYS
        loss += (down - loss) / RSI_DAYS
    if gain + loss == 0:
        return None  # the price never moved
    return float(100 * gain / (gain + loss))


def obv_slope(close: pd.Series, volume: pd.Series) -> float | None:
    """Slope, in shares per day, of a straight line through the last 20 values of
    on-balance volume: the running total of volume on up days minus down days."""
    if len(close) <= OBV_DAYS:
        return None
    # The total's starting point does not affect its slope, so only recent days matter.
    obv = (np.sign(close.diff()) * volume).iloc[-OBV_DAYS:].cumsum().to_numpy()
    days = np.arange(OBV_DAYS) - (OBV_DAYS - 1) / 2
    return float((days * obv).sum() / (days**2).sum())
