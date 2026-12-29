"""Pick headlines to label by hand: `python -m evals.news_labels [SHEET] [--per-stock N]`.

A new sheet never repeats an article from an older one, so it can test a revised prompt fairly.

The file goes in data/, which Git ignores, because the news text is not ours to publish. It shows no
model labels, so they cannot influence the person labelling.
"""

import argparse
import csv
import random
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from stock_agents.analysis.news import Article, remove_duplicates
from stock_agents.config import PROJECT_ROOT, load_config
from stock_agents.data.common import NEW_YORK
from stock_agents.data.news import Archive

LABELS_FOLDER = PROJECT_ROOT / "data" / "labels"
SEED = 42
# The label prompt was written while looking at news from this day on, so that would not be fair.
BEFORE = date(2026, 12, 9)
COLUMNS = ["label", "ticker", "headline", "summary", "date", "id"]


def used_ids(folder: Path) -> set[int]:
    ids = set()
    for path in folder.glob("*.csv"):
        # Excel may change the encoding, which does not affect the IDs.
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
            ids |= {int(row["id"]) for row in csv.DictReader(file)}
    return ids


def pick(
    articles: Iterable[Article], count: int, before: date, rng: random.Random
) -> list[Article]:
    """A random sample without duplicate stories, oldest first."""
    allowed = [
        article
        for article in remove_duplicates(articles)
        if article.public_at.astimezone(NEW_YORK).date() < before
    ]
    return sorted(rng.sample(allowed, count), key=lambda article: article.public_at)


def write_sheet(path: Path, picked: dict[str, list[Article]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # "x" refuses to overwrite finished labels. The "-sig" marker makes Excel read UTF-8.
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        for ticker, articles in picked.items():
            for a in articles:
                day = a.public_at.astimezone(NEW_YORK).date()
                writer.writerow(["", ticker, a.headline, a.summary, day, a.id])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sheet", nargs="?", default="headlines")
    parser.add_argument("--per-stock", type=int, default=10)
    args = parser.parse_args()
    path = LABELS_FOLDER / f"{args.sheet}.csv"
    config = load_config()
    used = used_ids(LABELS_FOLDER)
    rng = random.Random(SEED)
    picked = {}
    for ticker in config.demo_tickers:
        text = (config.data.news_archive_path / f"{ticker}.json").read_text(encoding="utf-8")
        unused = [a for a in Archive.model_validate_json(text).articles if a.id not in used]
        picked[ticker] = pick(unused, args.per_stock, BEFORE, rng)
    try:
        write_sheet(path, picked)
    except FileExistsError:
        raise SystemExit(f"{path} already exists. Move it first to make a new one.") from None
    print(f"Wrote {sum(map(len, picked.values()))} headlines to {path}")


if __name__ == "__main__":
    main()
