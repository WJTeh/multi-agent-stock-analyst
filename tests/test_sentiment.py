from datetime import UTC, date, datetime

import pytest

from stock_agents.analysis.news import Article
from stock_agents.analysis.sentiment import LabelledArticle, score_sentiment
from stock_agents.config import Config

AS_OF = date(2026, 6, 10)


def labelled(label: int, relevance: float, day: int = 10) -> LabelledArticle:
    published = datetime(2026, 6, day, 15, tzinfo=UTC)
    article = Article(
        id=day,
        created_at=published,
        updated_at=published,
        headline="Headline",
        summary="",
        source="test",
        url="https://example.com",
    )
    return LabelledArticle(article=article, label=label, relevance=relevance)


@pytest.fixture
def score(raw_config):
    config = Config.model_validate(raw_config).scoring.sentiment
    return lambda *articles: score_sentiment(list(articles), AS_OF, config)


def test_older_and_less_relevant_articles_weigh_less(score):
    # Weights: 1.0 today; 0.8 x 0.5 = 0.4 after 3 days. (1.0 - 0.4) / 1.4
    result = score(labelled(1, 1.0), labelled(-1, 0.8, day=7))
    assert result.score == pytest.approx(0.6 / 1.4)
    assert result.confidence == pytest.approx(0.2)
    assert [item.label for item in result.relevant] == [1, -1]  # heaviest first


def test_only_relevant_articles_raise_the_confidence(score):
    result = score(labelled(1, 0.5), labelled(1, 0.49))
    assert result.confidence == pytest.approx(0.1)
    assert score(*[labelled(0, 1.0)] * 12).confidence == 1


def test_no_news_gives_no_score(score):
    assert (score().score, score().confidence) == (None, 0)
    assert score(labelled(1, 0.0)).score is None
