from datetime import date, datetime

import pandas as pd
import pytest

from stock_agents.analysis.prices import adjust_prices
from stock_agents.data.common import NEW_YORK
from stock_agents.data.prices import PriceDataError, YahooPriceProvider

START = date(2024, 1, 1)
EVENING = datetime(2024, 1, 8, 20, 0, tzinfo=NEW_YORK)


def yahoo_history() -> pd.DataFrame:
    """What Yahoo shows on 8 January for a stock that really traded at
    100, 110, 108, 54 (after a 2-for-1 split) and 60.
    It paid $2.20 before the split (4 January), so Yahoo shows $1.10.
    """
    close = [50.0, 55.0, 54.0, 54.0, 60.0]
    index = pd.DatetimeIndex(
        ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"], tz=NEW_YORK
    )
    return pd.DataFrame(
        {
            "Open": close,
            "High": close,
            "Low": close,
            "Close": close,
            "Adj Close": close,
            "Volume": [200, 200, 200, 200, 200],
            "Dividends": [0, 0, 1.10, 0, 0],
            "Stock Splits": [0, 0, 0, 2.0, 0],
        },
        index=index,
    )


class FakeYahoo:
    def __init__(self, history: pd.DataFrame | None = None) -> None:
        self.history = yahoo_history() if history is None else history
        self.calls = 0

    def __call__(self, ticker: str, start: date) -> pd.DataFrame:
        self.calls += 1
        return self.history


def provider(tmp_path, yahoo, now=EVENING) -> YahooPriceProvider:
    return YahooPriceProvider(
        tmp_path, START, download=yahoo, now=lambda: now, sleep=lambda _: None
    )


def test_prices_after_as_of_never_appear(tmp_path):
    prices = provider(tmp_path, FakeYahoo())
    for as_of in pd.date_range("2024-01-02", "2024-01-08"):
        assert prices.get_prices("AAA", as_of.date()).index.max() <= as_of


def test_later_split_is_invisible(tmp_path):
    before_split = provider(tmp_path, FakeYahoo()).get_prices("AAA", date(2024, 1, 4))
    assert before_split["close"].tolist() == [100, 110, 108]
    assert before_split["volume"].tolist() == [100, 100, 100]
    assert before_split["dividend"].tolist() == pytest.approx([0, 0, 2.20])
    assert before_split["split"].tolist() == [1, 1, 1]


def test_adjusted_prices_use_only_events_up_to_as_of(tmp_path):
    prices = provider(tmp_path, FakeYahoo())
    # 3 January: no events yet, so nothing changes.
    early = adjust_prices(prices.get_prices("AAA", date(2024, 1, 3)))
    assert early["close"].tolist() == [100, 110]
    # 4 January: the $2.20 dividend is 2% of the previous close of 110.
    middle = adjust_prices(prices.get_prices("AAA", date(2024, 1, 4)))
    assert middle["close"].tolist() == pytest.approx([98, 107.8, 108])
    # 8 January: the split halves everything before it as well.
    late = adjust_prices(prices.get_prices("AAA", date(2024, 1, 8)))
    assert late["close"].tolist() == pytest.approx([49, 53.9, 54, 54, 60])
    assert late["volume"].tolist() == [200] * 5


def test_split_and_dividend_on_the_same_day():
    traded = pd.DataFrame(
        {"close": [100.0, 49.0], "volume": [10.0, 20.0], "dividend": [0, 1.0], "split": [1.0, 2.0]}
    ).assign(open=lambda d: d.close, high=lambda d: d.close, low=lambda d: d.close)
    # 100 becomes 50 after the split; the $1 dividend is 2% of that.
    assert adjust_prices(traded)["close"].tolist() == pytest.approx([49, 49])


def test_unfinished_day_is_left_out(tmp_path):
    midday = EVENING.replace(hour=12)
    prices = provider(tmp_path, FakeYahoo(), now=midday).get_prices("AAA", date(2024, 1, 8))
    assert prices.index.max() == pd.Timestamp("2024-01-05")


def test_split_effective_on_an_unfinished_day_is_still_undone(tmp_path):
    history = yahoo_history().iloc[:4]  # Yahoo during 5 January, the day of the split
    now = datetime(2024, 1, 5, 12, 0, tzinfo=NEW_YORK)
    prices = provider(tmp_path, FakeYahoo(history), now=now).get_prices("AAA", date(2024, 1, 5))
    assert prices["close"].tolist() == [100, 110, 108]


def test_cache_is_reused_and_returns_identical_data(tmp_path):
    yahoo = FakeYahoo()
    first = provider(tmp_path, yahoo).get_prices("AAA", date(2024, 1, 8))
    second = provider(tmp_path, yahoo).get_prices("AAA", date(2024, 1, 8))
    earlier = provider(tmp_path, yahoo).get_prices("AAA", date(2024, 1, 3))
    assert yahoo.calls == 1
    pd.testing.assert_frame_equal(first, second, check_exact=True, check_freq=False)
    assert len(earlier) == 2


def test_cache_is_refreshed_when_a_later_day_is_needed(tmp_path):
    old = FakeYahoo(yahoo_history().iloc[:2])
    provider(tmp_path, old, now=datetime(2024, 1, 3, 20, tzinfo=NEW_YORK)).get_prices(
        "AAA", date(2024, 1, 3)
    )
    new = FakeYahoo()
    prices = provider(tmp_path, new).get_prices("AAA", date(2024, 1, 8))
    assert (new.calls, len(prices)) == (1, 5)
    assert len(list((tmp_path / "prices").iterdir())) == 1


def test_day_that_yahoo_publishes_late_is_asked_for_again(tmp_path):
    late = FakeYahoo(yahoo_history().iloc[[0, 1, 2, 3]])  # Monday 8 January is missing
    assert len(provider(tmp_path, late).get_prices("AAA", date(2024, 1, 8))) == 4
    complete = FakeYahoo()
    assert len(provider(tmp_path, complete).get_prices("AAA", date(2024, 1, 8))) == 5


def test_weekend_does_not_trigger_a_new_download(tmp_path):
    yahoo = FakeYahoo(yahoo_history().iloc[:4])  # ends on Friday 5 January
    sunday = datetime(2024, 1, 7, 20, 0, tzinfo=NEW_YORK)
    for _ in range(2):
        provider(tmp_path, yahoo, now=sunday).get_prices("AAA", date(2024, 1, 7))
    assert yahoo.calls == 1


@pytest.mark.parametrize("ticker", ["../AAA", "aaa", "", "AAA*"])
def test_invalid_ticker_is_rejected(tmp_path, ticker):
    with pytest.raises(PriceDataError, match="valid ticker"):
        provider(tmp_path, FakeYahoo()).get_prices(ticker, date(2024, 1, 8))


@pytest.mark.parametrize(("empty_answers", "succeeds"), [(2, True), (3, False)])
def test_empty_download_is_retried_twice(tmp_path, empty_answers, succeeds):
    answers = [yahoo_history().iloc[:0]] * empty_answers + [yahoo_history()]
    waits: list[float] = []
    prices = YahooPriceProvider(
        tmp_path,
        START,
        download=lambda ticker, start: answers.pop(0),
        now=lambda: EVENING,
        sleep=waits.append,
    )
    if succeeds:
        assert len(prices.get_prices("AAA", EVENING.date())) == 5
    else:
        with pytest.raises(PriceDataError, match="no prices"):
            prices.get_prices("AAA", EVENING.date())
    assert len(waits) == 2


def test_missing_data_raises_instead_of_being_filled(tmp_path):
    with pytest.raises(PriceDataError, match="no prices"):
        provider(tmp_path, FakeYahoo(yahoo_history().iloc[:0])).get_prices("AAA", EVENING.date())
    with pytest.raises(PriceDataError, match="on or before"):
        provider(tmp_path, FakeYahoo()).get_prices("AAA", date(2023, 12, 29))
    broken = yahoo_history()
    broken.iloc[2, 3] = float("nan")
    with pytest.raises(PriceDataError, match="incomplete"):
        provider(tmp_path / "b", FakeYahoo(broken)).get_prices("AAA", EVENING.date())
