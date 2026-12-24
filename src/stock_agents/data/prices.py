"""Daily prices as they were actually traded, with dividends and splits.

Yahoo's history is rewritten after every split, even with auto_adjust=False. We undo
that before caching. The cached rows then never change, and none of them reveal a split
or dividend that came later. Use `analysis.prices.adjust_prices` to compare over time.
"""

import time as clock
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Protocol

import pandas as pd
import yfinance as yf

from stock_agents.data.common import NEW_YORK, is_valid_ticker

# The market closes at 16:00. Wait until volumes have settled before trusting a day's bar.
DAY_COMPLETE_AT = time(18, 0)
# Yahoo sometimes returns nothing for a valid ticker and works again moments later.
RETRY_WAIT_SECONDS = (2, 5)

PRICE_COLUMNS = ["open", "high", "low", "close"]
COLUMNS = [*PRICE_COLUMNS, "volume", "dividend", "split"]
YAHOO_COLUMNS = {
    "Open": "open",
    "High": "high",
    "Low": "low",
    "Close": "close",
    "Volume": "volume",
    "Dividends": "dividend",
    "Stock Splits": "split",
}


class PriceDataError(RuntimeError):
    """Prices are missing or unusable."""


class PriceProvider(Protocol):
    def get_prices(self, ticker: str, as_of: date) -> pd.DataFrame:
        """Return traded daily prices up to and including the close on `as_of`.

        Indexed by date, with `COLUMNS`. `dividend` is cash per share and `split` is new
        shares per old share (1 on normal days), both on the ex-date.
        """
        ...


def download_from_yahoo(ticker: str, start: date) -> pd.DataFrame:
    return yf.Ticker(ticker).history(start=start.isoformat(), auto_adjust=False, actions=True)


def undo_split_adjustment(yahoo: pd.DataFrame) -> pd.DataFrame:
    """Turn Yahoo's split-adjusted history into prices, volumes and dividends as traded."""
    prices = yahoo.rename(columns=YAHOO_COLUMNS)[COLUMNS].astype(float)
    prices.index = pd.DatetimeIndex(prices.index).tz_localize(None).normalize().rename("date")
    prices["split"] = prices["split"].replace(0.0, 1.0)  # Yahoo writes 0 for "no split"
    # For each day, the product of all splits after it. On the ex-date itself the price
    # already trades on the new basis, so that day's own split is divided out.
    later_splits = prices["split"][::-1].cumprod()[::-1] / prices["split"]
    per_share = [*PRICE_COLUMNS, "dividend"]
    prices[per_share] = prices[per_share].mul(later_splits, axis=0)
    prices["volume"] = prices["volume"] / later_splits
    return prices


def _covered_through(last_row: date) -> date:
    """The last day the cache can vouch for: the final row, plus a weekend after a Friday.

    Yahoo sometimes publishes a day late, so a missing weekday must be asked for again.
    """
    return last_row + timedelta(days=2) if last_row.weekday() == 4 else last_row


class YahooPriceProvider:
    """yfinance prices with one CSV per ticker as cache."""

    def __init__(
        self,
        cache_path: Path,
        start: date,
        download: Callable[[str, date], pd.DataFrame] = download_from_yahoo,
        now: Callable[[], datetime] = lambda: datetime.now(NEW_YORK),
        sleep: Callable[[float], None] = clock.sleep,
    ) -> None:
        self._folder = cache_path / "prices"
        self._start = start
        self._download = download
        self._now = now
        self._sleep = sleep

    def get_prices(self, ticker: str, as_of: date) -> pd.DataFrame:
        if not is_valid_ticker(ticker):
            raise PriceDataError(f"not a valid ticker: {ticker!r}")
        needed_through = min(as_of, self._last_complete_day())
        prices = self._read_cache(ticker, needed_through)
        if prices is None:
            prices = self._refresh_cache(ticker)
        prices = prices.loc[: pd.Timestamp(needed_through)]
        if prices.empty:
            raise PriceDataError(f"no prices for {ticker} on or before {as_of}")
        return prices

    def _last_complete_day(self) -> date:
        """The latest calendar day whose bar, if there is one, is final."""
        now = self._now().astimezone(NEW_YORK)
        return now.date() if now.time() >= DAY_COMPLETE_AT else now.date() - timedelta(days=1)

    def _read_cache(self, ticker: str, needed_through: date) -> pd.DataFrame | None:
        """The file name holds the dates covered, so changing `start` also refetches."""
        for path in self._folder.glob(f"{ticker}_{self._start}_*.csv"):
            if date.fromisoformat(path.stem.rsplit("_", 1)[1]) >= needed_through:
                return pd.read_csv(path, index_col="date", parse_dates=["date"])
        return None

    def _refresh_cache(self, ticker: str) -> pd.DataFrame:
        through = self._last_complete_day()
        yahoo = self._download(ticker, self._start)
        for seconds in RETRY_WAIT_SECONDS:
            if not yahoo.empty:
                break
            self._sleep(seconds)
            yahoo = self._download(ticker, self._start)
        if yahoo.empty:
            raise PriceDataError(f"Yahoo returned no prices for {ticker}")
        # Undo splits before cutting: Yahoo may already have applied one that is effective today.
        prices = undo_split_adjustment(yahoo).loc[: pd.Timestamp(through)]
        if prices.empty:
            raise PriceDataError(f"Yahoo has no completed days for {ticker}")
        if prices[COLUMNS].isna().any(axis=None):
            raise PriceDataError(f"Yahoo returned incomplete rows for {ticker}")

        self._folder.mkdir(parents=True, exist_ok=True)
        covered = min(through, _covered_through(prices.index[-1].date()))
        path = self._folder / f"{ticker}_{self._start}_{covered}.csv"
        partial = path.with_suffix(".tmp")
        prices.to_csv(partial)
        partial.replace(path)  # a crash can never leave a half-written cache file
        for old in self._folder.glob(f"{ticker}_*.csv"):
            if old != path:
                old.unlink()
        return prices
