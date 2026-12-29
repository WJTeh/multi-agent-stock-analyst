"""Turn labelled news into a score from -1 to 1. See SPEC.md section 4."""

from datetime import date

from pydantic import BaseModel, ConfigDict

from stock_agents.analysis.news import Article
from stock_agents.config import SentimentConfig
from stock_agents.data.common import NEW_YORK


class LabelledArticle(BaseModel):
    model_config = ConfigDict(frozen=True)

    article: Article
    label: int  # -1, 0 or 1, set by the LLM
    relevance: float  # 0 to 1, set by the LLM


class SentimentScore(BaseModel):
    model_config = ConfigDict(frozen=True)

    score: float | None  # None if there is nothing to average
    confidence: float
    relevant: list[LabelledArticle]  # relevant enough to count, heaviest first


def article_weight(item: LabelledArticle, as_of: date, half_life_days: float) -> float:
    age = (as_of - item.article.public_at.astimezone(NEW_YORK).date()).days
    return item.relevance * 0.5 ** (age / half_life_days)


def score_sentiment(
    articles: list[LabelledArticle], as_of: date, config: SentimentConfig
) -> SentimentScore:
    """Every article counts by its weight. Only relevant ones raise the confidence."""

    def weight(item: LabelledArticle) -> float:
        return article_weight(item, as_of, config.half_life_days)

    total = sum(map(weight, articles))
    relevant = [item for item in articles if item.relevance >= config.min_relevance]
    return SentimentScore(
        score=sum(weight(item) * item.label for item in articles) / total if total else None,
        confidence=min(1, len(relevant) / config.full_confidence_articles),
        relevant=sorted(relevant, key=weight, reverse=True),
    )
