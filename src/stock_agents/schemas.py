"""Pydantic models that LLM answers must match."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

NonEmptyText = Annotated[str, Field(min_length=1)]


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
