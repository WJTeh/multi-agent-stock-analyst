"""The graph with invented data, a fake model and no network."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pandas as pd
import pytest
from fake_model import FakeModel, fake

from stock_agents.agents.analysts import filing_questions, label_articles
from stock_agents.agents.explain import find_problem
from stock_agents.agents.services import Services
from stock_agents.analyse import format_analysis
from stock_agents.analysis.news import Article
from stock_agents.analysis.scoring import Signal, combine_analysts
from stock_agents.config import Config
from stock_agents.data.filings import FilingsDataError
from stock_agents.data.fundamentals import FundamentalsDataError
from stock_agents.data.news import NewsDataError
from stock_agents.graph import build_graph, open_checkpoints, run_analysis
from stock_agents.rag.retrieve import Passage
from stock_agents.schemas import AnalystReport, CitedPoints, Evidence

AS_OF = date(2024, 6, 28)


def points(*items: tuple[str, list[str]]) -> str:
    return json.dumps({"points": [{"text": t, "evidence_ids": ids} for t, ids in items]})


def labels(*items: tuple[int, int, float]) -> str:
    return json.dumps(
        {"labels": [{"number": n, "label": label, "relevance": r} for n, label, r in items]}
    )


def article(id_: int) -> Article:
    published = datetime(2024, 6, 28, 2, tzinfo=UTC)  # still 27 June in New York
    return Article(
        id=id_,
        created_at=published,
        updated_at=published,
        headline=f"Story {id_}",
        summary="",
        source="test",
        url=f"https://example.com/{id_}",
    )


class FakeData:
    """Prices rise, revenue doubles in a year, and there are two news articles."""

    def get_prices(self, ticker: str, as_of: date) -> pd.DataFrame:
        days = pd.bdate_range(end=as_of, periods=300)
        close = [100 * 1.002**day for day in range(300)]
        return pd.DataFrame(
            {
                **dict.fromkeys(("open", "high", "low", "close"), close),
                "volume": 100.0,
                "split": 1.0,
                "dividend": 0.0,
            },
            index=days,
        )

    def get_fundamentals(self, ticker: str, as_of: date) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "revenue": [100.0] * 4 + [200.0] * 4,
                "net_income": [10.0] * 4 + [20.0] * 4,
                "operating_cash_flow": 15.0,
                "capex": 5.0,
                "equity": 200.0,
                "debt": float("nan"),
                "shares": 1.0,
                "shares_filed": date(2024, 5, 1),
            },
            index=pd.date_range("2022-06-30", periods=8, freq="QE"),
        )

    def get_news(self, ticker: str, as_of: date) -> list[Article]:
        return [article(1), article(2)]


PASSAGE = Passage(
    chunk_id="AAA-10Q-1",
    text="Revenue rose because of new stores.",
    form="10-Q",
    section="MD&A",
    period_end=date(2024, 3, 31),
    filed_at=date(2024, 5, 1),
    url="https://example.com/10q",
)

ANSWERS = {
    "technical_analyst": [points(("The trend is up (T1) today [T1, T2].", ["T1"]))],
    "retrieval_grader": [json.dumps({"relevant_ids": ["AAA-10Q-1"]})],
    "financial_analyst": [
        json.dumps(
            {
                "answerable": True,
                "claims": [
                    {"text": "New stores raised revenue.", "chunk_ids": ["AAA-10Q-1"]},
                    {"text": "Invented source.", "chunk_ids": ["AAA-10Q-9"]},
                ],
            }
        ),
        points(("Revenue grew by 100.0% on new stores.", ["F1", "C1"])),
    ],
    "sentiment_analyst": [
        labels((1, 1, 1.0), (2, 0, 0.6)),
        points(("News is mostly positive.", ["S1", "N1"])),
    ],
}


@pytest.fixture
def models() -> dict[str, FakeModel]:
    return {role: fake(*answers) for role, answers in ANSWERS.items()}


@pytest.fixture
def services(raw_config, models) -> Services:
    data = FakeData()
    return Services(
        config=Config.model_validate(raw_config),
        prices=data,
        fundamentals=data,
        news=data,
        index_filings=lambda ticker, as_of: None,
        search_filings=lambda text, ticker, as_of, recent_only: [PASSAGE],
        get_model=models.__getitem__,
    )


@pytest.fixture
def graph(tmp_path):
    with open_checkpoints(tmp_path / "checkpoints.sqlite") as checkpointer:
        yield build_graph(checkpointer)


def by_name(state) -> dict[str, AnalystReport]:
    return {report.analyst: report for report in state["reports"]}


def failing(error: Exception):
    def raise_error(*args):
        raise error

    return raise_error


def test_three_analysts_and_a_base_score(graph, services):
    state = run_analysis(graph, "AAA", AS_OF, services)
    reports = by_name(state)
    assert {report.status for report in reports.values()} == {"ok"}
    assert reports["technical"].score == pytest.approx(0.70)
    # Both articles are a day old, so the age cancels out: 1.0 / 1.6
    assert reports["sentiment"].score == pytest.approx(0.625)
    assert reports["technical"].summary == "The trend is up today. [T1]"
    assert state["base_score"] == pytest.approx(
        combine_analysts(state["reports"], services.config.scoring)
    )
    assert "News on 2024-06-27: Story 1." in reports["sentiment"].evidence[1].text
    assert "recommendation" not in state  # set by the judge step, which does not exist yet


def test_filing_claims_become_evidence_only_if_their_source_was_retrieved(graph, services):
    report = by_name(run_analysis(graph, "AAA", AS_OF, services))["financial"]
    [claim] = [item for item in report.evidence if item.id.startswith("C")]
    assert claim.text == (
        "Filing (10-Q for the period ended 2024-03-31): New stores raised revenue."
    )
    assert [(source.id, source.url) for source in claim.sources] == [("AAA-10Q-1", PASSAGE.url)]
    assert any("debt to equity" in note for note in report.notes)


def test_older_filings_are_searched_only_if_recent_ones_do_not_answer(graph, services, models):
    searches = []

    def search(text, ticker, as_of, recent_only):
        searches.append(recent_only)
        return [] if recent_only else [PASSAGE]

    services = replace(services, search_filings=search)
    report = by_name(run_analysis(graph, "AAA", AS_OF, services))["financial"]
    assert searches[:2] == [True, False]
    assert any(item.id == "C1" for item in report.evidence)


def test_a_failed_analyst_is_reported_and_the_others_continue(graph, services):
    def no_news(ticker, as_of):
        raise NewsDataError("history starts later")

    services.news.get_news = no_news
    state = run_analysis(graph, "AAA", AS_OF, services)
    failed = by_name(state)["sentiment"]
    assert (failed.status, failed.score, failed.evidence) == ("failed", None, [])
    assert failed.notes == ["history starts later"]
    assert state["base_score"] is not None
    assert "Sentiment: FAILED. history starts later" in format_analysis(state)


def test_an_analyst_with_two_invalid_answers_fails(graph, services, models):
    models["technical_analyst"] = fake(points(("It rose 99%.", ["T1"])))
    state = run_analysis(graph, "AAA", AS_OF, services)
    failed = by_name(state)["technical"]
    assert failed.status == "failed" and "99" in failed.notes[0]
    assert len(models["technical_analyst"].seen) == 2


def test_two_failures_are_insufficient_data(graph, services):
    services.news.get_news = failing(NewsDataError("no news"))
    services.fundamentals.get_fundamentals = failing(FundamentalsDataError("no facts"))
    state = run_analysis(graph, "AAA", AS_OF, services)
    assert (state["base_score"], state["recommendation"]) == (None, "INSUFFICIENT_DATA")
    assert "INSUFFICIENT_DATA" in format_analysis(state)


def test_missing_filings_leave_ratios_only_and_say_so(graph, services, models):
    models["financial_analyst"] = fake(points(("Revenue grew.", ["F1"])))
    services = replace(services, index_filings=failing(FilingsDataError("none filed")))
    report = by_name(run_analysis(graph, "AAA", AS_OF, services))["financial"]
    assert report.status == "ok"
    assert any("ratios only" in note for note in report.notes)
    assert models["retrieval_grader"].seen == []


def test_a_stopped_run_resumes_without_repeating_finished_steps(tmp_path, services, models):
    path = tmp_path / "checkpoints.sqlite"
    loads = []
    services = replace(services, index_filings=lambda ticker, as_of: loads.append(ticker))
    working = services.get_model

    def model_is_down(role):
        if role == "technical_analyst":
            raise ConnectionError("Ollama is not running")
        return working(role)

    with open_checkpoints(path) as checkpointer, pytest.raises(ConnectionError):
        broken = replace(services, get_model=model_is_down)
        run_analysis(build_graph(checkpointer), "AAA", AS_OF, broken)
    with open_checkpoints(path) as checkpointer:  # as after a restart
        graph = build_graph(checkpointer)
        state = run_analysis(graph, "AAA", AS_OF, services)
        assert loads == ["AAA"]
        assert len(state["reports"]) == 3
        assert all(isinstance(report, AnalystReport) for report in state["reports"])
        # A finished run is returned from the file, without any new call.
        assert run_analysis(graph, "AAA", AS_OF, services) == state
        assert len(models["technical_analyst"].seen) == 1


def test_new_run_replaces_the_saved_one(graph, services, models):
    run_analysis(graph, "AAA", AS_OF, services)
    for role, answers in ANSWERS.items():
        models[role] = fake(*answers)
    state = run_analysis(graph, "AAA", AS_OF, services, new=True)
    assert len(state["reports"]) == 3
    assert len(models["technical_analyst"].seen) == 1


def report(analyst: str, score: float | None, confidence: float | None, status="ok"):
    return AnalystReport(analyst=analyst, status=status, score=score, confidence=confidence)


def test_analysts_are_weighted_by_importance_and_confidence(services):
    scoring = services.config.scoring
    # (0.40 x 0.5 x 1.0 + 0.35 x 1.0 x -0.2) / (0.40 x 0.5 + 0.35 x 1.0)
    pair = [report("financial", 1.0, 0.5), report("technical", -0.2, 1.0)]
    assert combine_analysts(pair, scoring) == pytest.approx(0.13 / 0.55)
    failed = report("sentiment", None, None, "failed")
    assert combine_analysts([*pair, failed], scoring) == pytest.approx(0.13 / 0.55)


def test_an_analyst_with_zero_confidence_does_not_count(services):
    reports = [report("technical", 1.0, 1.0), report("sentiment", 0.5, 0.0)]
    assert combine_analysts(reports, services.config.scoring) is None


def test_points_may_only_use_ids_and_numbers_from_their_evidence():
    evidence = [
        Evidence(id="T1", text="RSI(14): 74.0, overbought"),
        Evidence(id="T2", text="Momentum: +12.5%"),
    ]

    def problem(text, *ids):
        answer = CitedPoints.model_validate({"points": [{"text": text, "evidence_ids": ids}]})
        return find_problem(answer, evidence)

    assert problem("The 14-day RSI of 74 is high", "T1") is None
    assert "do not exist: T9" in problem("The RSI is high", "T9")
    assert "12.5 is in T2" in problem("Momentum is 12.5%", "T1")  # the wrong evidence is cited
    assert "99 is not in the evidence" in problem("Momentum is 99%", "T2")
    assert problem("Momentum is 12.5%", "[T2]") is None


def test_filing_questions_follow_the_signals_and_the_limit():
    def signal(name, points):
        return Signal(name=name, values={name: 0.0}, points=points, weight=1)

    signals = [
        signal("revenue_growth", -1),
        signal("margin_change", 0),
        signal("fcf_yield", -1),
        signal("pe_to_median", 1),
    ]
    questions = [
        "Total revenue decreased from a year ago, driven by which segments or products?",
        "What are the main reasons for capital spending?",
    ]
    assert filing_questions(signals, 3) == questions
    assert filing_questions(signals, 1) == questions[:1]


def test_labels_are_matched_by_number_and_a_missing_one_is_retried():
    model = fake(labels((1, 1, 1.0)), labels((2, -1, 0.5), (1, 1, 1.0)), labels((1, 0, 0.0)))
    result = label_articles([article(n) for n in (1, 2, 3)], "AAA", model, batch_size=2)
    assert [(item.article.id, item.label) for item in result] == [(1, 1), (2, -1), (3, 0)]
    assert "one label for each article" in model.seen[1][-1].content
