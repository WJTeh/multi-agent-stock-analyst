"""News articles and duplicate removal."""

import re
from collections.abc import Iterable
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Article(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    created_at: datetime
    updated_at: datetime
    headline: str
    summary: str
    source: str
    url: str

    @property
    def public_at(self) -> datetime:
        """When this text became public. An edited article counts from its last edit,
        because the edit may contain later information."""
        return max(self.created_at, self.updated_at)


def remove_duplicates(articles: Iterable[Article]) -> list[Article]:
    """Keep the earliest article for each headline, ignoring case and punctuation.

    Similar headlines are kept: "Jefferies adjusts price target" and "HSBC adjusts price
    target" are different stories, although most of their words match.
    """
    first: dict[str, Article] = {}
    for article in sorted(articles, key=lambda article: article.public_at):
        first.setdefault(" ".join(re.findall(r"\w+", article.headline.lower())), article)
    return list(first.values())
