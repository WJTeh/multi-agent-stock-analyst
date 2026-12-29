"""The graph's state, and Pydantic models that LLM answers must match."""

import operator
from datetime import date
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, Field, field_validator

NonEmptyText = Annotated[str, Field(min_length=1)]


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
    summary: str = ""  # written by the LLM, with evidence IDs added by code
    evidence: list[Evidence] = []
    notes: list[str] = []  # set by code: why it failed, or what is missing


class AnalysisState(TypedDict, total=False):
    ticker: str
    as_of: date
    data_errors: dict[str, str]  # by data type, from loading
    reports: Annotated[list[AnalystReport], operator.add]  # parallel-safe
    base_score: float | None
    recommendation: Recommendation


class CitedPoint(BaseModel):
    text: NonEmptyText = Field(description="One sentence, without evidence IDs")
    evidence_ids: list[str] = Field(min_length=1, description="IDs of the evidence it is based on")

    @field_validator("evidence_ids")
    @classmethod
    def without_brackets(cls, ids: list[str]) -> list[str]:
        """Models often copy the brackets too, as in "[T1]". That is the same citation."""
        return [id_.strip("[]() ") for id_ in ids]


class CitedPoints(BaseModel):
    """An analyst's explanation. Each point is checked against the evidence it cites."""

    points: list[CitedPoint] = Field(min_length=1, max_length=4)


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
    """The judge's bounded change to the score, backed by evidence."""

    adjustment: float = Field(ge=-0.15, le=0.15, description="Between -0.15 and 0.15")
    reason: NonEmptyText
    evidence_ids: list[str] = Field(min_length=1, description="IDs of the evidence relied on")
