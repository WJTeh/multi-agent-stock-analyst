from fake_model import fake
from graph_fixtures import AS_OF, PASSAGE, points

from stock_agents.agents.describe import metric_evidence
from stock_agents.agents.report import NO_OVERVIEW, escape, render_report
from stock_agents.analysis.scoring import Signal
from stock_agents.graph import run_analysis
from stock_agents.schemas import AnalystReport, Evidence, Source


def test_the_report_holds_the_result_the_reasons_and_the_sources(graph, services, models):
    state = run_analysis(graph, "AAA", AS_OF, services)
    report = state["report_md"]
    assert report.startswith("# AAA: BUY\n\nAs of 2024-06-28. Educational project")
    assert "\n\nModel: fake-local (judge: fake-hosted). Code sets" in report
    assert f"**Final score {state['final_score']:+.2f}** (base score" in report
    assert "Revenue grew by 100.0%. [F1] New stores raised revenue. [C1]" in report
    assert "| Technical | +0.70 | 1.00 | 0.35 |" in report
    assert "## Judge\n\nNew stores may keep raising revenue. [C1]" in report
    assert "- Sentiment analysis has low confidence: 0.20." in report
    assert f"([AAA-10Q-1](<{PASSAGE.url}>))" in report
    assert "- Not available: debt to equity" in report
    assert "recommendation: BUY" in models["report_writer"].seen[0][0].content


def test_a_failed_overview_is_reported_and_the_rest_is_kept(graph, services, models):
    wrong = [("It rose 77%.", ["F1"])] * 3
    models["report_writer"] = fake(points(*wrong))
    state = run_analysis(graph, "AAA", AS_OF, services)
    assert NO_OVERVIEW in state["report_md"]
    assert "77" not in state["report_md"]
    assert "## Bull case" in state["report_md"]


def test_a_judge_that_only_comments_is_labelled(services):
    scoring = services.config.scoring.model_copy(update={"judge_moves_score": False})
    config = services.config.model_copy(update={"scoring": scoring})
    state = {
        "ticker": "AAA",
        "as_of": AS_OF,
        "reports": [],
        "base_score": 0.1,
        "bull_case": "Up.",
        "bear_case": "Down.",
        "adjustment": 0.0,
        "judge_reason": "Even.",
        "final_score": 0.1,
        "recommendation": "HOLD",
        "risk_flags": [],
    }
    report = render_report(state, "Text.", config)
    assert "## Judge (comment only, not in the score)\n\nEven." in report
    assert "## Risk warnings\n\nNone." in report


def test_outside_text_cannot_add_links_or_formatting(services):
    evidence = [
        Evidence(
            id="N1",
            text="News: [Click](http://bad.example) <b>now</b>\n# Title",
            sources=[Source(id="1", url="javascript:alert(1)")],
        )
    ]
    state = {
        "ticker": "AAA",
        "as_of": AS_OF,
        "reports": [AnalystReport(analyst="sentiment", status="ok", evidence=evidence)],
        "final_score": None,
        "recommendation": "INSUFFICIENT_DATA",
    }
    report = render_report(state, "", services.config)
    assert r"\[Click\](http://bad.example) \<b\>now\</b\> # Title (article)" in report
    assert "javascript" not in report
    assert escape("a|b") == r"a\|b"


def test_code_states_the_comparisons_that_models_get_wrong():
    trend = {"close": 458.91, "sma50": 498.11, "sma200": 448.47}
    signals = [
        Signal(name="trend", values=trend, points=0, weight=1),
        Signal(name="pe_to_median", values={"pe_to_median": 1.28}, points=-1, weight=1),
    ]
    first, second = metric_evidence(signals, "T")
    assert "below the 50-day average and above the 200-day average" in first.text
    assert "1.28 times its own 5-year median, so above the median" in second.text
