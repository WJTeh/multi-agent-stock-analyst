"""Make prices comparable over time."""

import pandas as pd

PRICE_COLUMNS = ["open", "high", "low", "close"]


def adjust_prices(traded: pd.DataFrame) -> pd.DataFrame:
    """Adjust traded prices for the splits and dividends inside the given rows.

    The last row keeps its real price and earlier rows are scaled to match. If the rows
    stop at `as_of`, so do the events, which keeps later information out of the result.
    """
    # Splits after each day. A split applies from its ex-date, so exclude the day's own.
    later_splits = traded["split"][::-1].cumprod()[::-1] / traded["split"]
    prices = traded[PRICE_COLUMNS].div(later_splits, axis=0)
    dividend = traded["dividend"] / later_splits

    # A dividend lowers every price before its ex-date by its share of the previous close.
    kept = (1 - dividend / prices["close"].shift(1)).fillna(1.0)
    later_dividends = kept[::-1].cumprod()[::-1] / kept

    adjusted = prices.mul(later_dividends, axis=0)
    adjusted["volume"] = traded["volume"] * later_splits
    return adjusted
