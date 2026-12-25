"""Requests to the SEC, shared by the financials and filings providers."""

import os
import time

import httpx
from dotenv import load_dotenv

from stock_agents.config import PROJECT_ROOT

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SECONDS_BETWEEN_REQUESTS = 0.15  # the SEC allows 10 requests per second


class SecClient:
    """Identifies itself, as the SEC asks. Failures raise the caller's own `error` type."""

    def __init__(self, error: type[RuntimeError]) -> None:
        self._error = error

    def get_json(self, url: str) -> dict:
        return self._get(url).json()

    def get_text(self, url: str) -> str:
        return self._get(url).text

    def _get(self, url: str) -> httpx.Response:
        load_dotenv(PROJECT_ROOT / ".env")
        user_agent = os.environ.get("SEC_USER_AGENT")
        if not user_agent:
            raise self._error("SEC_USER_AGENT is not set. Add it to .env.")
        time.sleep(SECONDS_BETWEEN_REQUESTS)
        try:
            response = httpx.get(url, headers={"User-Agent": user_agent}, timeout=60)
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise self._error(f"SEC request failed: {error}") from error
        return response


def find_cik(tickers: dict, ticker: str) -> int | None:
    """The SEC's company number, from the content of `TICKERS_URL`."""
    return next((c["cik_str"] for c in tickers.values() if c["ticker"] == ticker), None)
