"""Check free access and history depth of the Alpaca news API (SPEC.md section 6).

Usage: python -m evals.news_check
Counts articles in the 14 days before several past dates for every demo stock.
"""

from datetime import UTC, datetime, timedelta

import httpx

from stock_agents.config import load_config
from stock_agents.data.news import NEWS_URL, PAGE_LIMIT, auth_headers

WINDOW = timedelta(days=14)
YEARS_BACK = [0, 1, 3, 5]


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
        config = load_config()
        for ticker in config.demo_tickers:
            symbol = config.data.news_symbols.get(ticker, ticker)
            print(ticker, *(count_articles(client, symbol, end) for end in ends), sep="\t")


if __name__ == "__main__":
    main()
