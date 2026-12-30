from collections import Counter

import pytest

from evals.judge import build_state, load_cases, read_points, summarise, summarise_case
from stock_agents.config import Config

CASE = {"name": "a", "expected": "none", "base_score": 0.23}


@pytest.fixture
def scoring(raw_config):
    return Config.model_validate(raw_config).scoring


def test_the_fixed_cases_are_complete():
    cases = load_cases()
    assert Counter(case["expected"] for case in cases) == {"none": 4, "higher": 3, "lower": 3}
    for case in cases:
        if case["expected"] != "none":
            assert any(id_.startswith("C") for id_ in case["evidence"])


def test_runs_only_change_the_order_of_the_evidence():
    case = load_cases()[0]
    first, second = (build_state(case, run)["reports"][0].evidence for run in (0, 1))
    assert [item.id for item in first] == list(case["evidence"])
    assert first != second
    assert sorted(first, key=str) == sorted(second, key=str)


def test_a_case_is_stable_up_to_a_spread_of_005(scoring):
    stable = summarise_case(CASE, [0.10, 0.15, 0.10], scoring)
    assert stable["stable"] and stable["right_direction"] == 0
    assert stable["recommendations"] == ["BUY"] * 3 and stable["base_recommendation"] == "HOLD"
    assert not summarise_case(CASE, [0.0, 0.0, 0.06], scoring)["stable"]


def test_both_kinds_of_case_must_reach_the_direction_mark(scoring):
    none = summarise_case(CASE, [0.0] * 5, scoring)
    good = summarise_case(CASE | {"expected": "lower"}, [-0.05] * 4 + [0.0], scoring)
    bad = summarise_case(CASE | {"expected": "lower"}, [-0.05] * 3 + [0.0] * 2, scoring)
    assert summarise([none, good])["passed_direction"]
    assert not summarise([none, bad])["passed_direction"]


def test_points_are_read_from_the_evidence_text():
    assert read_points("RSI(14): 72.5, overbought. Effect on score: negative.") == -1
    assert read_points("Filing (10-Q): Revenue increased.") is None
    for case in load_cases():
        for id_, text in case["evidence"].items():
            assert (read_points(text) is None) == id_.startswith("C")
