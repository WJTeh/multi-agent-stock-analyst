"""Company news from Alpaca, kept in a permanent local archive."""

import os
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import Protocol

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel

from stock_agents.analysis.news import Article, remove_duplicates
from stock_agents.config import PROJECT_ROOT, DataConfig
from stock_agents.data.common import NEW_YORK, is_valid_ticker

NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
PAGE_LIMIT = 50  # the most articles the API returns per page
SECONDS_BETWEEN_REQUESTS = 0.3  # Alpaca allows 200 requests per minute
REFRESH_AFTER = timedelta(hours=1)
# Ask again for the last day, in case an article was listed late.
OVERLAP = timedelta(days=1)


class NewsDataError(RuntimeError):
    """News is unavailable. This is different from a quiet period with no articles."""


class NewsProvider(Protocol):
    def get_news(self, ticker: str, as_of: date) -> list[Article]:
        """Return the news of the days up to the end of `as_of`, oldest first, without
        duplicates. An empty list means the period was covered and nothing was published.
        """
        ...


class Archive(BaseModel):
    fetched_through: datetime
    articles: list[Article]


def auth_headers() -> dict[str, str]:
    load_dotenv(PROJECT_ROOT / ".env")
    key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise NewsDataError("ALPACA_API_KEY and ALPACA_SECRET_KEY are not set. Add them to .env.")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def download_from_alpaca(symbol: str, start: datetime, end: datetime) -> list[Article]:
    """Every article in the period, following the API's pages."""
    params = {
        "symbols": symbol,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "limit": PAGE_LIMIT,
        "sort": "asc",
    }
    articles: list[Article] = []
    with httpx.Client(headers=auth_headers(), timeout=30) as client:
        while True:
            try:
                response = client.get(NEWS_URL, params=params)
                response.raise_for_status()
            except httpx.HTTPError as error:
                raise NewsDataError(f"Alpaca request failed: {error}") from error
            page = response.json()
            articles += [Article.model_validate(item) for item in page["news"]]
            if not page.get("next_page_token"):
                return articles
            params["page_token"] = page["next_page_token"]
            time.sleep(SECONDS_BETWEEN_REQUESTS)


class AlpacaNewsProvider:
    def __init__(
        self,
        config: DataConfig,
        download: Callable[[str, datetime, datetime], list[Article]] = download_from_alpaca,
        now: Callable[[], datetime] = lambda: datetime.now(NEW_YORK),
    ) -> None:
        self._folder = config.news_archive_path
        self._start = config.news_start
        self._lookback = timedelta(days=config.news_lookback_days)
        self._symbols = config.news_symbols
        self._download = download
        self._now = now

    def get_news(self, ticker: str, as_of: date) -> list[Article]:
        if not is_valid_ticker(ticker):
            raise NewsDataError(f"not a valid ticker: {ticker!r}")
        first_day = as_of - self._lookback + timedelta(days=1)
        if first_day < self._start:
            raise NewsDataError(f"news for {as_of} is incomplete: history starts {self._start}")
        window_start = _start_of_day(first_day)
        window_end = _start_of_day(as_of + timedelta(days=1))
        articles = self._load(ticker, min(window_end, self._now()))
        return remove_duplicates(a for a in articles if window_start <= a.public_at < window_end)

    def _load(self, ticker: str, needed_through: datetime) -> list[Article]:
        path = self._folder / f"{ticker}.json"
        archive = None
        if path.exists():
            archive = Archive.model_validate_json(path.read_text(encoding="utf-8"))
            if archive.fetched_through >= needed_through - self._allowed_age(needed_through):
                return archive.articles
        return self._update(ticker, path, archive).articles

    def _allowed_age(self, needed_through: datetime) -> timedelta:
        """Past days must be fully covered. Today's news may be up to an hour old."""
        today = _start_of_day(self._now().astimezone(NEW_YORK).date())
        return REFRESH_AFTER if needed_through > today else timedelta(0)

    def _update(self, ticker: str, path: Path, archive: Archive | None) -> Archive:
        """Add new articles. Nothing already archived is ever changed or removed."""
        now = self._now()
        start = archive.fetched_through - OVERLAP if archive else _start_of_day(self._start)
        new = self._download(self._symbols.get(ticker, ticker), start, now)
        by_id = {article.id: article for article in new}
        if archive:
            by_id |= {article.id: article for article in archive.articles}
        updated = Archive(
            fetched_through=now,
            articles=sorted(by_id.values(), key=lambda article: article.created_at),
        )
        self._folder.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".tmp")
        partial.write_text(updated.model_dump_json(indent=1), encoding="utf-8")
        partial.replace(path)
        return updated


def _start_of_day(day: date) -> datetime:
    return datetime.combine(day, clock_time.min, tzinfo=NEW_YORK)
