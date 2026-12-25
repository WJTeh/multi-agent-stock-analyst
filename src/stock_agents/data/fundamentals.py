"""Quarterly financials from the SEC's free `companyfacts` API."""

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol

import pandas as pd

from stock_agents.analysis.quarters import ALL_TAGS, Fact, build_quarters
from stock_agents.data.common import NEW_YORK, is_valid_ticker
from stock_agents.data.sec import TICKERS_URL, SecClient, find_cik

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
REFRESH_AFTER = timedelta(hours=1)
STAMP_FORMAT = "%Y%m%dT%H%M%S%z"


class FundamentalsDataError(RuntimeError):
    """Financial statements are missing or unusable."""


class FundamentalsProvider(Protocol):
    def get_fundamentals(self, ticker: str, as_of: date) -> pd.DataFrame:
        """Return quarterly financials as known at the end of `as_of`.

        See `analysis.quarters.build_quarters` for the columns.
        """
        ...


class SecFundamentalsProvider:
    def __init__(
        self,
        cache_path: Path,
        predecessor_ciks: dict[str, list[int]],
        get_json: Callable[[str], dict] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(NEW_YORK),
    ) -> None:
        self._folder = cache_path / "fundamentals"
        self._predecessor_ciks = predecessor_ciks
        self._get_json = get_json or SecClient(FundamentalsDataError).get_json
        self._now = now

    def get_fundamentals(self, ticker: str, as_of: date) -> pd.DataFrame:
        if not is_valid_ticker(ticker):
            raise FundamentalsDataError(f"not a valid ticker: {ticker!r}")
        rows = self._read_cache(ticker, as_of)
        if rows is None:
            rows = self._refresh_cache(ticker)
        facts = [fact for fact in map(_to_fact, rows) if fact.filed <= as_of]
        quarters = build_quarters(facts)
        if quarters.empty:
            raise FundamentalsDataError(f"no financials for {ticker} filed by {as_of}")
        return quarters

    def _read_cache(self, ticker: str, as_of: date) -> list[list] | None:
        """A download covers every day before it, and its own day for a short while."""
        for path in self._folder.glob(f"{ticker}_*.json"):
            downloaded = datetime.strptime(path.stem.rsplit("_", 1)[1], STAMP_FORMAT)
            covers_day = downloaded.astimezone(NEW_YORK).date() > as_of
            if covers_day or self._now() - downloaded < REFRESH_AFTER:
                return json.loads(path.read_text(encoding="utf-8"))
        return None

    def _refresh_cache(self, ticker: str) -> list[list]:
        now = self._now()
        ciks = [self._find_cik(ticker), *self._predecessor_ciks.get(ticker, [])]
        rows = [
            row for cik in ciks for row in _extract_rows(self._get_json(FACTS_URL.format(cik=cik)))
        ]
        self._folder.mkdir(parents=True, exist_ok=True)
        path = self._folder / f"{ticker}_{now.strftime(STAMP_FORMAT)}.json"
        partial = path.with_suffix(".tmp")
        partial.write_text(json.dumps(rows), encoding="utf-8")
        partial.replace(path)
        for old in self._folder.glob(f"{ticker}_*.json"):
            if old != path:
                old.unlink()
        return rows

    def _find_cik(self, ticker: str) -> int:
        cik = find_cik(self._get_json(TICKERS_URL), ticker)
        if cik is None:
            raise FundamentalsDataError(f"the SEC does not list {ticker}")
        return cik


def _extract_rows(document: dict) -> list[list]:
    """Keep only the tags we use: [tag, start, end, value, filed]."""
    return [
        [tag, fact.get("start"), fact["end"], fact["val"], fact["filed"]]
        for taxonomy in ("us-gaap", "dei")
        for tag, details in document["facts"].get(taxonomy, {}).items()
        if tag in ALL_TAGS
        for unit in ("USD", "shares")
        for fact in details["units"].get(unit, [])
    ]


def _to_fact(row: list) -> Fact:
    tag, start, end, value, filed = row
    return Fact(
        tag=tag,
        start=date.fromisoformat(start) if start else None,
        end=date.fromisoformat(end),
        value=float(value),
        filed=date.fromisoformat(filed),
    )
