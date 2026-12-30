"""The debate and risk steps of the graph, with the invented data from graph_fixtures.py."""

from dataclasses import replace

import pytest
from fake_model import fake
from graph_fixtures import AS_OF, decision, failing, points

from stock_agents.agents.debate import NO_CASE, NO_FILING, _argue, _vague_period, _wrong_side
from stock_agents.analyse import format_analysis
from stock_agents.analysis.scoring import clip, recommend
from stock_agents.data.filings import FilingsDataError
from stock_agents.graph import build_graph, open_checkpoints, run_analysis
from stock_agents.schemas import AnalystReport, DebateCase, Evidence


def run(graph, services):
    return run_analysis(graph, "AAA", AS_OF, services)


def test_the_debate_ends_in_a_recommendation(graph, services, models):
    state = run(graph, services)
    assert state["bull_case"] == "Revenue grew by 100.0%. [F1]"
    assert state["bear_case"] == "The RSI is overbought. [T4]"
    assert state["judge_reason"] == "New stores may keep raising revenue. [C1]"
    assert state["adjustment"] == 0.1
    assert state["final_score"] == pytest.approx(state["base_score"] + 0.1)
    assert state["recommendation"] == "BUY"
    assert "judge +0.10" in format_analysis(state)
    assert state["bull_case"] in models["bear"].seen[0][0].content
    judge_prompt = models["judge"].seen[0][0].content
    assert state["bull_case"] in judge_prompt and state["bear_case"] in judge_prompt


@pytest.mark.parametrize(
    ("direction", "size", "used"),
    [("higher", 0.3, 0.15), ("lower", 2, -0.15), ("lower", 0.05, -0.05), ("none", 0.1, 0)],
)
def test_code_sets_the_sign_and_limit(graph, services, models, direction, size, used):
    models["judge"] = fake(decision(direction, size, "New stores opened.", ["C1"]))
    assert run(graph, services)["adjustment"] == used


@pytest.mark.parametrize(
    "answer",
    [
        decision("higher", 0.1, "Unknown source.", ["C9"]),
        decision("higher", 0.1, "Sales may rise 77%.", ["C1"]),
        decision("higher", float("nan"), "New stores opened.", ["C1"]),
        decision("higher", -0.1, "New stores opened.", ["C1"]),
        decision("higher", 0.1, "The news is good.", ["C1", "N1"]),  # already in the base score
    ],
)
def test_an_invalid_judge_leaves_the_base_score(graph, services, models, answer):
    models["judge"] = fake(answer)
    state = run(graph, services)
    assert len(models["judge"].seen) == 2  # one retry
    assert state["adjustment"] == 0
    assert state["final_score"] == pytest.approx(state["base_score"])
    assert "the judge gave no valid answer" in state["judge_reason"]


@pytest.mark.parametrize("side", ["bull", "bear"])
def test_the_judge_is_not_asked_after_only_one_side(graph, services, models, side):
    models[side] = fake(points(("It rose 77%.", ["F1"])))
    state = run(graph, services)
    assert state[f"{side}_case"] == ""
    assert state["adjustment"] == 0
    assert f"the {side} gave no valid answer" in state["judge_reason"]
    assert state["recommendation"] == "BUY"  # from the base score
    assert models["judge"].seen == []
    assert f"{side.capitalize()} case: none" in format_analysis(state)


def test_recommendation_limits_are_included(services):
    scoring = services.config.scoring
    scores = [0.25, 0.249, -0.249, -0.25]
    assert [recommend(score, scoring) for score in scores] == ["BUY", "HOLD", "HOLD", "SELL"]
    assert clip(0.1 + 0.15, 1) == 0.25
    assert clip(0.95 + 0.15, 1) == 1


def test_risk_warnings_do_not_change_the_score(graph, services):
    state = run(graph, services)
    assert state["risk_flags"] == [
        "Sentiment analysis has low confidence: 0.20.",
        "Earnings release expected around 2024-07-04 (estimated from past releases).",
    ]
    assert state["final_score"] == pytest.approx(state["base_score"] + state["adjustment"])


def test_unknown_earnings_dates_are_reported(graph, services):
    services = replace(services, earnings_dates=failing(FilingsDataError("SEC is down")))
    assert "Next earnings date unknown: SEC is down" in run(graph, services)["risk_flags"]


def test_a_run_stopped_in_the_debate_resumes_there(tmp_path, services, models):
    path = tmp_path / "checkpoints.sqlite"

    def judge_is_down(role):
        if role == "judge":
            raise ConnectionError("Ollama is not running")
        return models[role]

    with open_checkpoints(path) as checkpointer, pytest.raises(ConnectionError):
        run(build_graph(checkpointer), replace(services, get_model=judge_is_down))
    with open_checkpoints(path) as checkpointer:
        assert run(build_graph(checkpointer), services)["adjustment"] == 0.1
    assert len(models["technical_analyst"].seen) == len(models["bull"].seen) == 1


def test_a_run_finished_before_the_debate_existed_is_run_again(graph, services):
    config = {"configurable": {"thread_id": f"AAA-{AS_OF}-small"}}
    old = {"ticker": "AAA", "as_of": AS_OF, "reports": [], "base_score": 0.9}
    graph.update_state(config, old, as_node="risk_check")
    state = run(graph, services)
    assert len(state["reports"]) == 3
    assert state["base_score"] != 0.9


def test_a_case_must_use_evidence_for_its_own_side():
    evidence = [
        Evidence(id="T1", text="Trend up", points=1),
        Evidence(id="T4", text="Overbought", points=-1),
        Evidence(id="C1", text="New stores"),
    ]

    def problem(side, *ids, items=evidence):
        points = [{"text": "A point.", "evidence_ids": [id_]} for id_ in ids]
        return _wrong_side(side, DebateCase.model_validate({"points": points}), items)

    assert problem("bear", "T1", "T4") is None
    assert "negative effect: T4" in problem("bear", "T1", "C1")
    assert "T4" in problem("bear")  # it may not give up while there is a case
    assert "positive effect: T1" in problem("bull", "T4")
    assert problem("bear", "C1", items=evidence[::2]) is None  # nothing negative to use


def test_the_judge_only_comments_when_it_may_not_move_the_score(graph, services):
    config = services.config
    scoring = config.scoring.model_copy(update={"judge_moves_score": False})
    services = replace(services, config=config.model_copy(update={"scoring": scoring}))
    state = run(graph, services)
    assert state["adjustment"] == 0
    assert state["final_score"] == pytest.approx(state["base_score"])
    assert state["judge_reason"] == "New stores may keep raising revenue. [C1]"


def test_the_judge_needs_a_filing_to_move_the_score(graph, services, models):
    models["judge"] = fake(decision("higher", 0.1, "Revenue is growing.", ["F1", "T1"]))
    state = run(graph, services)
    assert state["adjustment"] == 0
    assert state["final_score"] == pytest.approx(state["base_score"])
    assert state["judge_reason"] == f"Revenue is growing. [F1, T1] {NO_FILING}"


def test_vague_periods_are_rejected_unless_the_evidence_uses_them():
    evidence = [
        Evidence(id="C1", text="A gain in the third quarter of 2025"),
        Evidence(id="C2", text="Sales fell from the prior quarter"),
    ]

    def problem(text, id_):
        points = [{"text": text, "evidence_ids": [id_]}]
        return _vague_period(DebateCase.model_validate({"points": points}), evidence)

    assert '"Last quarter"' in problem("Last quarter had a gain.", "C1")
    assert problem("The third quarter of 2025 had a gain.", "C1") is None
    assert problem("Sales fell from the prior quarter.", "C2") is None


def test_a_side_without_any_evidence_may_say_so(services, models):
    models["bear"] = fake(points())
    evidence = [Evidence(id="T1", text="Trend up", points=1)]
    state = {"reports": [AnalystReport(analyst="technical", status="ok", evidence=evidence)]}
    assert _argue("bear", "Argue", state, services) == {"bear_case": NO_CASE}
