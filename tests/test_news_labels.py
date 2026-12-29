import csv
import random
from datetime import UTC, date, datetime

import pytest

from evals.news_labels import pick, used_ids, write_sheet
from stock_agents.analysis.news import Article


def article(id_: int, day: int, headline: str) -> Article:
    published = datetime(2026, 12, day, 15, tzinfo=UTC)
    return Article(
        id=id_,
        created_at=published,
        updated_at=published,
        headline=headline,
        summary="Summary",
        source="test",
        url="https://example.com",
    )


def test_sample_leaves_out_duplicates_and_days_used_for_the_prompt():
    articles = [article(1, 3, "A"), article(2, 2, "B"), article(3, 4, "a!"), article(4, 9, "C")]
    picked = pick(articles, 2, date(2026, 12, 9), random.Random(1))
    assert [a.id for a in picked] == [2, 1]


def test_sheet_has_empty_labels_and_is_never_overwritten(tmp_path):
    path = tmp_path / "labels" / "headlines.csv"
    write_sheet(path, {"AAA": [article(1, 3, "A")]})
    with path.open(encoding="utf-8-sig", newline="") as file:
        [row] = csv.DictReader(file)
    assert (row["label"], row["ticker"], row["headline"], row["id"]) == ("", "AAA", "A", "1")
    assert used_ids(path.parent) == {1}  # so the next sheet leaves this article out
    with pytest.raises(FileExistsError):
        write_sheet(path, {})
