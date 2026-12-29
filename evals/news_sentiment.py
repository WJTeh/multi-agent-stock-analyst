"""Compare news labels with labels made by hand: `python -m evals.news_sentiment PROFILE [SHEET]`.

See evals/news_labels.py for how the headlines were chosen. The result holds article IDs and labels
only, because the news text is not ours to publish.
"""

import argparse
import csv
import json
import time
from collections import Counter
from pathlib import Path

from evals.news_labels import LABELS_FOLDER
from stock_agents.agents.analysts import label_articles
from stock_agents.config import PROJECT_ROOT, load_config
from stock_agents.data.news import Archive
from stock_agents.llm import build_model

PASS_MARK = 0.80  # SPEC.md section 7
LABELS = (-1, 0, 1)


def read_labels(path: Path) -> dict[str, dict[int, int]]:
    """Hand labels by ticker and article ID. Excel may change the encoding of the other columns."""
    labels: dict[str, dict[int, int]] = {}
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
        for row in csv.DictReader(file):
            label = int(row["label"])
            if label not in LABELS:
                raise ValueError(f"article {row['id']}: the label must be -1, 0 or 1, not {label}")
            labels.setdefault(row["ticker"], {})[int(row["id"])] = label
    return labels


def summarise(rows: list[dict]) -> dict:
    """`hand_model` counts pairs of labels. "0/-1" is neutral by hand but negative by the model."""
    pairs = Counter((row["hand"], row["model"]) for row in rows)
    hand = Counter(row["hand"] for row in rows)
    agreement = sum(pairs[label, label] for label in LABELS) / len(rows)
    return {
        "agreement": agreement,
        "passed": agreement >= PASS_MARK,
        "always_neutral_agreement": hand[0] / len(rows),
        "agreement_by_hand_label": {
            str(label): pairs[label, label] / hand[label] for label in LABELS if hand[label]
        },
        "hand_model": {f"{h}/{m}": pairs[h, m] for h in LABELS for m in LABELS},
        "mean_label": {who: sum(row[who] for row in rows) / len(rows) for who in ("hand", "model")},
    }


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=config.models.profiles)
    parser.add_argument("sheet", nargs="?", default="headlines", help="file name in data/labels/")
    args = parser.parse_args()
    model = build_model(config.models.profiles[args.profile])
    rows = []
    started = time.perf_counter()
    for ticker, hand in read_labels(LABELS_FOLDER / f"{args.sheet}.csv").items():
        text = (config.data.news_archive_path / f"{ticker}.json").read_text(encoding="utf-8")
        by_id = {article.id: article for article in Archive.model_validate_json(text).articles}
        articles = [by_id[id_] for id_ in hand]
        for item in label_articles(articles, ticker, model, config.agents.articles_per_batch):
            id_ = item.article.id
            rows.append(
                {
                    "ticker": ticker,
                    "id": id_,
                    "hand": hand[id_],
                    "model": item.label,
                    "relevance": item.relevance,
                }
            )
    summary = summarise(rows) | {"seconds": round(time.perf_counter() - started, 1)}
    name = f"news_sentiment_{args.sheet}_{args.profile}.json"
    path = PROJECT_ROOT / "evals" / "results" / name
    path.write_text(json.dumps({"summary": summary, "articles": rows}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
