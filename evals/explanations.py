"""Prepare reports for the manual check of AI explanations: `python -m evals.explanations PROFILE`.

SPEC.md section 7 asks for 20 reports without wrong numbers or directions. Code already rejects
invented numbers and sources, so a person looks for what code cannot see, such as "rose" for a fall.
Each sentence is listed with the evidence it cites. Finished reports are saved in the checkpoint
file, so a stopped run continues where it was.
"""

import argparse
import re
import time
from datetime import date

from stock_agents.agents.describe import all_evidence, in_order
from stock_agents.agents.services import real_services
from stock_agents.config import PROJECT_ROOT, load_config
from stock_agents.graph import build_graph, open_checkpoints, run_analysis
from stock_agents.schemas import AnalysisState

# Not used while the prompts were written, so the test is fair. Two dates x 10 stocks = 20 reports.
DATES = (date(2026, 8, 28), date(2026, 11, 20))
# The format written by `format_points`: a sentence, then its evidence IDs.
POINT = re.compile(r"(.+?) \[([A-Z]\d+(?:, [A-Z]\d+)*)\](?:\s+|$)", re.DOTALL)
OVERVIEW = re.compile(r"## Overview\n\n(.*?)\n\n## Scores", re.DOTALL)

INTRO = """\
# Do the AI's sentences describe their evidence correctly?

Only mark mistakes. Put a letter in the brackets before the sentence:

- `n`: a wrong number or direction, such as "rose" for a fall or "above" for below. The target is 0.
- `o`: another mistake, such as a wrong period, or a cause the evidence does not give.

Then put `x` after "Checked" for that report, so that an unmarked sentence means it is correct.
"""


def split_points(text: str) -> list[tuple[str, list[str]]]:
    """Each sentence with the IDs it cites. Notes written by code have none and are left out."""
    return [(sentence.strip(), ids.split(", ")) for sentence, ids in POINT.findall(text)]


def ai_texts(state: AnalysisState) -> dict[str, str]:
    """Every text an LLM wrote, by its heading in the report."""
    overview = OVERVIEW.search(state["report_md"])
    return {
        "Overview": overview.group(1) if overview else "",
        "Bull": state.get("bull_case", ""),
        "Bear": state.get("bear_case", ""),
        "Judge": state.get("judge_reason", ""),
        **{report.analyst.capitalize(): report.summary for report in in_order(state["reports"])},
    }


def format_report(state: AnalysisState) -> str:
    evidence = {item.id: item.text for item in all_evidence(state)}
    lines = [
        f"## {state['ticker']}, {state['as_of']}: {state['recommendation']}",
        "",
        "Checked [ ]",
    ]
    for title, text in ai_texts(state).items():
        lines += ["", f"### {title}", ""]
        points = split_points(text)
        if not points:
            lines.append("No AI sentences.")
        for sentence, ids in points:
            lines.append(f"- [ ] **{sentence}**")
            lines += [f"  - {id_}: {evidence[id_]}" for id_ in ids]
    return "\n".join(lines) + "\n"


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=config.models.profiles)
    args = parser.parse_args()
    path = PROJECT_ROOT / "evals" / "results" / f"explanations_{args.profile}.md"
    if path.exists():
        parser.error(f"{path} exists and may hold your marks. Move it first.")
    config = config.model_copy(update={"models": config.models.using(args.profile)})
    services = real_services(config)
    reports = []
    with open_checkpoints(config.data.cache_path / "checkpoints.sqlite") as checkpointer:
        graph = build_graph(checkpointer)
        for as_of in DATES:
            for ticker in config.demo_tickers:
                start = time.perf_counter()
                state = run_analysis(graph, ticker, as_of, services)
                reports.append(format_report(state))
                failed = [r.analyst for r in state["reports"] if r.status == "failed"]
                seconds = time.perf_counter() - start
                print(
                    f"{ticker} {as_of}: {state['recommendation']}, {seconds:.0f} s, "
                    f"failed: {', '.join(failed) or 'none'}",
                    flush=True,
                )
    intro = f"{INTRO}\nModel: {config.models.describe()}\n"
    path.write_text("\n".join([intro, *reports]), encoding="utf-8")
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
