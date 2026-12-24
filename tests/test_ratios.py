"""Eight simple quarters, with expected values worked out by hand."""

from datetime import date

import pandas as pd
import pytest

from stock_agents.analysis import ratios


@pytest.fixture
def quarters() -> pd.DataFrame:
    """Trailing revenue 400 then 500, net income 40 then 60, free cash flow 80 - 30 = 50."""
    index = pd.date_range("2023-03-31", periods=8, freq="QE", name="quarter_end")
    return pd.DataFrame(
        {
            "revenue": [100.0] * 4 + [110.0, 120.0, 130.0, 140.0],
            "net_income": [10.0] * 4 + [15.0] * 4,
            "operating_cash_flow": [0.0] * 4 + [20.0] * 4,
            "capex": [0.0] * 4 + [7.5] * 4,
            "equity": [100.0] * 7 + [240.0],
            "debt": [500.0] * 7 + [120.0],
            "shares": [1.0] * 7 + [50.0],
            "shares_filed": [date(2024, 1, 1)] * 7 + [date(2025, 2, 10)],
        },
        index=index,
    )


def traded(close: float, split: float = 1.0) -> pd.DataFrame:
    """The split, if any, takes effect after the share count was filed."""
    return pd.DataFrame(
        {"close": [99.0, 99.0, close], "split": [1.0, split, 1.0]},
        index=pd.DatetimeIndex(["2025-02-10", "2025-02-11", "2025-02-12"]),
    )


def test_ratios_match_hand_calculation(quarters):
    assert ratios.revenue_growth(quarters) == pytest.approx(0.25)  # 500 / 400 - 1
    assert ratios.margin_change(quarters) == pytest.approx(0.02)  # 12% - 10%
    assert ratios.return_on_equity(quarters) == pytest.approx(0.25)  # 60 / 240
    assert ratios.debt_to_equity(quarters) == pytest.approx(0.5)  # 120 / 240
    assert ratios.market_cap(quarters, traded(20)) == 1000  # 50 shares at 20
    assert ratios.fcf_yield(quarters, traded(20)) == pytest.approx(0.05)  # 50 / 1000
    assert ratios.price_to_earnings(quarters, traded(24)) == pytest.approx(20)  # 1200 / 60


def test_market_cap_counts_only_splits_after_the_share_count_was_filed(quarters):
    assert ratios.market_cap(quarters, traded(10, split=2)) == 1000
    already_counted = traded(20)
    already_counted.loc["2025-02-10", "split"] = 2.0
    assert ratios.market_cap(quarters, already_counted) == 1000


def test_negative_equity_and_losses_are_unavailable(quarters):
    quarters["equity"] = -1.0
    quarters["net_income"] = -5.0
    assert ratios.return_on_equity(quarters) is None
    assert ratios.debt_to_equity(quarters) is None
    assert ratios.price_to_earnings(quarters, traded(20)) is None
    assert ratios.margin_change(quarters) == pytest.approx(-20 / 500 - -20 / 400)


def test_missing_values_make_only_their_own_ratio_unavailable(quarters):
    quarters.iloc[-1, quarters.columns.get_loc("debt")] = float("nan")
    quarters.iloc[-2, quarters.columns.get_loc("capex")] = float("nan")
    assert ratios.debt_to_equity(quarters) is None
    assert ratios.fcf_yield(quarters, traded(20)) is None
    assert ratios.return_on_equity(quarters) == pytest.approx(0.25)


def test_a_skipped_quarter_is_not_treated_as_a_full_year(quarters):
    assert ratios.trailing_sum(quarters.drop(quarters.index[5]), "revenue") is None
    # The trailing year is complete, but the comparison would not be with a year ago.
    assert ratios.revenue_growth(quarters.drop(quarters.index[3])) is None
    assert ratios.revenue_growth(quarters.iloc[1:]) is None


def test_pe_to_median():
    assert ratios.pe_to_median(15, [10, 20, 90], min_months=3) == 0.75
    assert ratios.pe_to_median(15, [10, 20], min_months=3) is None
    assert ratios.pe_to_median(None, [10, 20, 90], min_months=3) is None
