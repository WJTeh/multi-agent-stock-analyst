"""Check free access and history depth of the Alpaca news API (SPEC.md section 6).

Usage: python -m evals.news_check
Counts articles in the 14 days before several past dates for every demo stock.
"""

import os
from datetime import UTC, datetime, timedelta

import httpx
from dotenv import load_dotenv

from stock_agents.config import PROJECT_ROOT, load_config

NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
PAGE_LIMIT = 50  # the most articles the API returns per page
WINDOW = timedelta(days=14)
YEARS_BACK = [0, 1, 3, 5]


def auth_headers() -> dict[str, str]:
    load_dotenv(PROJECT_ROOT / ".env")
    key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise SystemExit("Set ALPACA_API_KEY and ALPACA_SECRET_KEY in .env first.")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def count_articles(client: httpx.Client, ticker: str, end: datetime) -> str:
    params = {
        "symbols": ticker,
        "start": (end - WINDOW).isoformat(),
        "end": end.isoformat(),
        "limit": PAGE_LIMIT,
    }
    response = client.get(NEWS_URL, params=params)
    response.raise_for_status()
    body = response.json()
    return f"{len(body['news'])}{'+' if body.get('next_page_token') else ''}"


def main() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    ends = [now - timedelta(days=365 * years) for years in YEARS_BACK]
    print("ticker", *(end.date() for end in ends), sep="\t")
    with httpx.Client(headers=auth_headers(), timeout=30) as client:
        for ticker in load_config().demo_tickers:
            print(ticker, *(count_articles(client, ticker, end) for end in ends), sep="\t")


if __name__ == "__main__":
    main()
