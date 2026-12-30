"""Analyse a stock: `python -m stock_agents.analyse TICKER [--as-of DATE] [--profile NAME]`."""

import argparse
import sys
from datetime import date, datetime

from stock_agents.agents.services import real_services
from stock_agents.config import load_config
from stock_agents.data.common import NEW_YORK, is_valid_ticker
from stock_agents.graph import build_graph, open_checkpoints, run_analysis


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
    print(state["report_md"])


if __name__ == "__main__":
    main()
