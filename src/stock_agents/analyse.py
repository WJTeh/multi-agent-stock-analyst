"""Analyse a stock: `python -m stock_agents.analyse TICKER [--as-of DATE] [--profile NAME]`."""

import argparse
import sys
from datetime import date, datetime

from stock_agents.agents.services import real_services
from stock_agents.config import load_config
from stock_agents.data.common import NEW_YORK, is_valid_ticker
from stock_agents.graph import build_graph, open_checkpoints, run_analysis
from stock_agents.schemas import AnalysisState, AnalystReport


def format_report(report: AnalystReport) -> str:
    title = report.analyst.capitalize()
    if report.status == "failed":
        return f"{title}: FAILED. {' '.join(report.notes)}"
    score = "n/a" if report.score is None else f"{report.score:+.2f}"
    lines = [f"{title}: score {score}, confidence {report.confidence:.2f}"]
    if report.summary:
        lines.append(report.summary)
    lines += [f"Note: {note}" for note in report.notes]
    for item in report.evidence:
        lines.append(f"  [{item.id}] {item.text}")
        lines += [f"      {source.id}: {source.url}" for source in item.sources]
    return "\n".join(lines)


def format_analysis(state: AnalysisState) -> str:
    parts = [
        f"{state['ticker']} as of {state['as_of']}. Educational project, not financial advice."
    ]
    parts += [format_report(report) for report in state["reports"]]
    if state["base_score"] is None:
        parts.append("INSUFFICIENT_DATA: too few analysts have a usable score.")
    else:
        parts += [
            f"Bull case: {state['bull_case'] or 'none'}",
            f"Bear case: {state['bear_case'] or 'none'}",
            f"Judge: {state['judge_reason']}",
            "\n".join(
                ["Risk warnings:", *(f"- {flag}" for flag in state["risk_flags"] or ["none"])]
            ),
            f"{state['recommendation']}: final score {state['final_score']:+.2f} "
            f"(base {state['base_score']:+.2f}, judge {state['adjustment']:+.2f})",
        ]
    return "\n\n".join(parts)


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(NEW_YORK).date(), metavar="DATE"
    )
    parser.add_argument(
        "--profile", choices=config.models.profiles, help="use this model for every agent"
    )
    parser.add_argument("--new", action="store_true", help="discard the saved result and run again")
    args = parser.parse_args()
    if not is_valid_ticker(args.ticker):
        parser.error(f"not a valid ticker: {args.ticker!r}")
    if args.profile:
        config = config.model_copy(update={"models": config.models.using(args.profile)})
    sys.stdout.reconfigure(errors="replace")  # some consoles cannot print every symbol
    with open_checkpoints(config.data.cache_path / "checkpoints.sqlite") as checkpointer:
        state = run_analysis(
            build_graph(checkpointer), args.ticker, args.as_of, real_services(config), args.new
        )
    print(format_analysis(state))


if __name__ == "__main__":
    main()
