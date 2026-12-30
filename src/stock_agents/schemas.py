"""The graph's state, and Pydantic models that LLM answers must match."""

import operator
from datetime import date
from typing import Annotated, Literal, TypedDict

from pydantic import AfterValidator, BaseModel, Field

NonEmptyText = Annotated[str, Field(min_length=1)]


def _without_brackets(ids: list[str]) -> list[str]:
    """Models often copy the brackets too, as in "[T1]". That is the same citation."""
    return [id_.strip("[]() ") for id_ in ids]


EvidenceIds = Annotated[list[str], Field(min_length=1), AfterValidator(_without_brackets)]


Analyst = Literal["technical", "financial", "sentiment"]
Recommendation = Literal["BUY", "HOLD", "SELL", "INSUFFICIENT_DATA"]


class Source(BaseModel):
    """A filing passage or news article that a reader can open."""

    id: str
    url: str


class Evidence(BaseModel):
    """One fact that later agents may cite by `id`. Metric texts are written by code."""

    id: str  # T: technical, F: financial, C: filing claim, S: sentiment total, N: news article
    text: str
    points: int | None = None  # the effect on the score: -1, 0 or 1
    sources: list[Source] = []  # empty for a calculated metric


class AnalystReport(BaseModel):
    analyst: Analyst
    status: Literal["ok", "failed"]
    score: float | None = None  # -1 to 1, set by code
    confidence: float | None = None  # 0 to 1, set by code
    summary: str = ""  # by the LLM, with evidence IDs added by code; empty if it failed
    evidence: list[Evidence] = []
    notes: list[str] = []  # set by code: why it failed, or what is missing


class AnalysisState(TypedDict, total=False):
    ticker: str
    as_of: date
    data_errors: dict[str, str]  # by data type, from loading
    reports: Annotated[list[AnalystReport], operator.add]  # parallel-safe
    base_score: float | None
    bull_case: str  # empty if it failed
    bear_case: str
    adjustment: float  # the judge's change to the base score, limited by code
    judge_reason: str  # for the adjustment, or why there is none
    final_score: float | None
    recommendation: Recommendation
    risk_flags: list[str]
    report_md: str


class CitedPoint(BaseModel):
    text: NonEmptyText = Field(description="One sentence, without evidence IDs")
    evidence_ids: EvidenceIds = Field(description="IDs of the evidence it is based on")


class CitedPoints(BaseModel):
    """An explanation. Code checks each point against the evidence it cites."""

    points: list[CitedPoint] = Field(min_length=1, max_length=4)


class Overview(CitedPoints):
    """The start of the report."""

    points: list[CitedPoint] = Field(min_length=3, max_length=5)


class DebateCase(CitedPoints):
    """One side of the debate. No points means that the evidence holds no case for this side."""

    points: list[CitedPoint] = Field(max_length=4)


class NumberedLabel(BaseModel):
    number: int = Field(description="The article's number")
    label: Literal[-1, 0, 1] = Field(description="-1 negative, 0 neutral, 1 positive")
    relevance: float = Field(ge=0, le=1, description="How much it matters to this stock's value")


class ArticleLabels(BaseModel):
    """Labels for a batch of articles, one each."""

    labels: list[NumberedLabel]


class ArticleLabel(BaseModel):
    """Sentiment of one news article for one stock."""

    label: Literal[-1, 0, 1] = Field(description="-1 negative, 0 neutral, 1 positive")
    relevance: float = Field(ge=0, le=1, description="How much the article is about this stock")


class MetricSummary(BaseModel):
    """An analyst's explanation of numbers that were calculated in Python."""

    summary: NonEmptyText = Field(description="Two or three sentences using only the given numbers")
    metrics_used: list[str] = Field(min_length=1, description="Names of the metrics mentioned")


class RelevanceGrade(BaseModel):
    """Whether a retrieved filing chunk helps answer a question."""

    relevant: bool
    reason: NonEmptyText


class JudgeDecision(BaseModel):
    """The judge's proposed change to the score. Code sets its sign and limits its size.

    Models answer in field order, so the reason comes first. With the number first, the judge often
    picked one that contradicted its own reason.
    """

    reason: NonEmptyText = Field(
        description="What the base score misses, or why it needs no change"
    )
    evidence_ids: EvidenceIds = Field(description="IDs of the evidence relied on")
    direction: Literal["higher", "lower", "none"] = Field(
        description="Where the score should move, following from the reason"
    )
    size: float = Field(ge=0, allow_inf_nan=False, description="From 0 to 0.15")
