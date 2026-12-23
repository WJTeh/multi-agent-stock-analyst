from datetime import date, datetime, timedelta

import pytest

from stock_agents.analysis.news import Article, remove_duplicates
from stock_agents.config import DataConfig
from stock_agents.data import news
from stock_agents.data.common import NEW_YORK
from stock_agents.data.news import AlpacaNewsProvider, NewsDataError, auth_headers

NOW = datetime(2024, 3, 20, 12, 0, tzinfo=NEW_YORK)


def article(id: int, created: str, headline: str | None = None, updated: str | None = None):
    created_at = datetime.fromisoformat(created).replace(tzinfo=NEW_YORK)
    updated_at = datetime.fromisoformat(updated).replace(tzinfo=NEW_YORK) if updated else created_at
    return Article(
        id=id,
        created_at=created_at,
        updated_at=updated_at,
        headline=headline or f"Story {id}",
        summary="",
        source="test",
        url="https://example.com",
    )


class FakeAlpaca:
    def __init__(self, *articles: Article) -> None:
        self.articles = articles
        self.calls: list[tuple] = []

    def __call__(self, symbol, start, end) -> list[Article]:
        self.calls.append((symbol, start, end))
        return [a for a in self.articles if start <= a.created_at <= end]


def provider(tmp_path, alpaca, now=NOW, **settings) -> AlpacaNewsProvider:
    config = DataConfig(
        cache_dir=tmp_path,
        price_start=date(2024, 1, 1),
        news_archive_dir=tmp_path,  # an absolute path replaces the project folder
        news_start=date(2024, 1, 1),
        news_lookback_days=14,
        **settings,
    )
    return AlpacaNewsProvider(config, download=alpaca, now=lambda: now)


def ids(articles: list[Article]) -> list[int]:
    return [a.id for a in articles]


def test_only_the_14_days_up_to_as_of_are_returned(tmp_path):
    alpaca = FakeAlpaca(
        article(1, "2024-02-25T23:59"),
        article(2, "2024-02-26T00:00"),
        article(3, "2024-03-10T23:59"),
        article(4, "2024-03-11T00:00"),
    )
    assert ids(provider(tmp_path, alpaca).get_news("AAA", date(2024, 3, 10))) == [2, 3]


def test_article_edited_after_as_of_is_hidden(tmp_path):
    alpaca = FakeAlpaca(article(1, "2024-03-08T09:00", updated="2024-03-12T09:00"))
    prices = provider(tmp_path, alpaca)
    assert prices.get_news("AAA", date(2024, 3, 10)) == []
    assert ids(prices.get_news("AAA", date(2024, 3, 12))) == [1]


def test_duplicates_keep_the_earliest_and_similar_stories_stay():
    articles = [
        article(1, "2024-03-09T09:00", "ACME beats forecasts!"),
        article(2, "2024-03-08T09:00", "Acme Beats Forecasts"),
        article(3, "2024-03-08T10:00", "Jefferies adjusts price target on Acme"),
        article(4, "2024-03-08T11:00", "HSBC adjusts price target on Acme"),
    ]
    assert ids(remove_duplicates(articles)) == [2, 3, 4]


def test_no_coverage_is_an_error_but_a_quiet_period_is_not(tmp_path):
    prices = provider(tmp_path, FakeAlpaca())
    assert prices.get_news("AAA", date(2024, 1, 14)) == []
    with pytest.raises(NewsDataError, match="history starts"):
        prices.get_news("AAA", date(2024, 1, 13))


def test_archive_is_reused_for_past_days(tmp_path):
    alpaca = FakeAlpaca(article(1, "2024-03-08T09:00"))
    provider(tmp_path, alpaca).get_news("AAA", date(2024, 3, 20))
    much_later = NOW + timedelta(days=30)
    provider(tmp_path, alpaca, now=much_later).get_news("AAA", date(2024, 3, 19))
    assert len(alpaca.calls) == 1


def test_unfinished_day_is_fetched_again(tmp_path):
    before = FakeAlpaca(article(1, "2024-03-20T09:00"))
    provider(tmp_path, before).get_news("AAA", date(2024, 3, 20))
    provider(tmp_path, before, now=NOW + timedelta(minutes=59)).get_news("AAA", NOW.date())
    assert len(before.calls) == 1
    # The next day, all of 20 March is needed, not just the part before noon.
    after = FakeAlpaca(article(2, "2024-03-20T18:00"))
    tomorrow = provider(tmp_path, after, now=NOW + timedelta(days=1))
    assert ids(tomorrow.get_news("AAA", date(2024, 3, 20))) == [1, 2]


def test_archive_keeps_articles_the_api_no_longer_returns(tmp_path):
    provider(tmp_path, FakeAlpaca(article(1, "2024-03-19T18:00", "First version"))).get_news(
        "AAA", NOW.date()
    )
    changed = FakeAlpaca(article(1, "2024-03-19T18:00", "Rewritten"))
    later = provider(tmp_path, changed, now=NOW + timedelta(hours=5))
    assert [a.headline for a in later.get_news("AAA", NOW.date())] == ["First version"]
    gone = provider(tmp_path, FakeAlpaca(), now=NOW + timedelta(days=2))
    assert ids(gone.get_news("AAA", date(2024, 3, 22))) == [1]


def test_ticker_is_mapped_to_its_news_symbol(tmp_path):
    alpaca = FakeAlpaca()
    provider(tmp_path, alpaca, news_symbols={"GOOGL": "GOOG"}).get_news("GOOGL", NOW.date())
    assert alpaca.calls[0][0] == "GOOG"


def test_failed_download_raises_and_leaves_the_archive_alone(tmp_path):
    provider(tmp_path, FakeAlpaca(article(1, "2024-03-19T09:00"))).get_news("AAA", NOW.date())
    saved = (tmp_path / "AAA.json").read_bytes()

    def broken(symbol, start, end):
        raise NewsDataError("Alpaca request failed")

    with pytest.raises(NewsDataError, match="failed"):
        provider(tmp_path, broken, now=NOW + timedelta(days=2)).get_news("AAA", date(2024, 3, 22))
    assert (tmp_path / "AAA.json").read_bytes() == saved


def test_missing_keys_and_bad_tickers_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(news, "load_dotenv", lambda *args: None)
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    with pytest.raises(NewsDataError, match="ALPACA_API_KEY"):
        auth_headers()
    with pytest.raises(NewsDataError, match="valid ticker"):
        provider(tmp_path, FakeAlpaca()).get_news("../A", NOW.date())
