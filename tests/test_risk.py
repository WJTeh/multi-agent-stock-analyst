from datetime import date, timedelta

import pandas as pd
import pytest

from stock_agents.analysis.risk import (
    coverage_flags,
    earnings_flags,
    next_earnings,
    volatility,
    volatility_flags,
)
from stock_agents.config import Config
from stock_agents.schemas import AnalystReport

# Real NVIDIA release dates.
RELEASES = [date(2025, 11, 19), date(2026, 2, 25), date(2026, 5, 20), date(2026, 8, 26)]


@pytest.fixture
def config(raw_config):
    return Config.model_validate(raw_config).risk


def test_volatility_is_the_yearly_spread_of_the_latest_returns():
    # +10% and -10% in turn: the sample deviation of four such returns is 0.11547.
    calm, wild = [100.0] * 5, [110.0, 99.0, 108.9, 98.01]
    assert volatility(pd.Series(calm + wild), 4) == pytest.approx(0.11547 * 252**0.5, rel=1e-4)
    assert volatility(pd.Series(wild), 4) is None  # four prices give only three returns


def test_volatility_is_flagged_only_above_the_limit(config):
    assert volatility_flags(0.40, config) == []
    assert "55% a year over the last 60" in volatility_flags(0.55, config)[0]
    assert "unknown" in volatility_flags(None, config)[0]


def test_next_earnings_is_last_years_release_moved_by_52_weeks():
    assert next_earnings(RELEASES, date(2026, 11, 10)) == date(2026, 11, 18)
    assert next_earnings(RELEASES[:0], date(2026, 11, 10)) is None


def test_a_late_release_stays_expected_until_it_is_published():
    assert next_earnings(RELEASES, date(2026, 11, 20)) == date(2026, 11, 18)
    published = [*RELEASES, date(2026, 11, 17)]
    assert next_earnings(published, date(2026, 11, 20)) == date(2027, 2, 24)


def test_an_extra_release_does_not_shift_the_estimate():
    extra = [*RELEASES, date(2026, 10, 1)]
    assert next_earnings(extra, date(2026, 11, 10)) == date(2026, 11, 18)


def test_releases_after_the_analysis_date_are_ignored():
    as_of = date(2026, 11, 10)
    assert next_earnings([*RELEASES, date(2026, 11, 17)], as_of) == next_earnings(RELEASES, as_of)


def test_earnings_are_flagged_as_an_estimate_within_14_days(config):
    day = date(2026, 11, 18)
    [flag] = earnings_flags(RELEASES, day - timedelta(days=14), config)
    assert "2026-11-18 (estimated" in flag
    assert earnings_flags(RELEASES, day - timedelta(days=15), config) == []
    assert "unknown" in earnings_flags([], day, config)[0]


def test_failed_unusable_and_uncertain_analysts_are_flagged(config):
    def report(analyst, status="ok", score=0.5, confidence=0.9):
        return AnalystReport(analyst=analyst, status=status, score=score, confidence=confidence)

    flags = coverage_flags(
        [
            report("technical", "failed", None, None),
            report("sentiment", confidence=0.0),
            report("financial", confidence=0.4),
        ],
        config,
    )
    assert "low confidence: 0.40" in flags[0]
    assert "no usable score" in flags[1]
    assert "failed" in flags[2]
    assert coverage_flags([report("technical", confidence=0.5)], config) == []
