"""Invented data, model answers and fixtures for tests that run the whole graph."""

import json
from datetime import UTC, date, datetime

import pandas as pd
import pytest
from fake_model import FakeModel, fake

from stock_agents.agents.services import Services
from stock_agents.analysis.news import Article
from stock_agents.config import Config
from stock_agents.graph import build_graph, open_checkpoints
from stock_agents.rag.retrieve import Passage

AS_OF = date(2024, 6, 28)


def points(*items: tuple[str, list[str]]) -> str:
    return json.dumps({"points": [{"text": t, "evidence_ids": ids} for t, ids in items]})


def labels(*items: tuple[int, int, float]) -> str:
    return json.dumps(
        {"labels": [{"number": n, "label": label, "relevance": r} for n, label, r in items]}
    )


def decision(direction: str, size: float, reason: str, ids: list[str]) -> str:
    answer = {"reason": reason, "evidence_ids": ids, "direction": direction, "size": size}
    return json.dumps(answer)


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
    "bull": [points(("Revenue grew by 100.0%.", ["F1"]))],
    "bear": [points(("The RSI is overbought.", ["T4"]))],
    "report_writer": [
        points(
            ("Revenue grew by 100.0%.", ["F1"]),
            ("New stores raised revenue.", ["C1"]),
            ("The RSI is overbought.", ["T4"]),
        )
    ],
    "judge": [decision("higher", 0.1, "New stores may keep raising revenue.", ["C1"])],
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
        earnings_dates=lambda ticker, as_of: [date(2023, 7, 6)],  # 52 weeks later: 4 July 2024
        get_model=models.__getitem__,
    )


@pytest.fixture
def graph(tmp_path):
    with open_checkpoints(tmp_path / "checkpoints.sqlite") as checkpointer:
        yield build_graph(checkpointer)


def failing(error: Exception):
    def raise_error(*args):
        raise error

    return raise_error
