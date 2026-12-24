"""Print technical and financial scores: `python -m stock_agents.scores [--as-of DATE]`."""

import argparse
from datetime import date, datetime

import pandas as pd

from stock_agents.analysis.prices import adjust_prices
from stock_agents.analysis.ratios import price_to_earnings
from stock_agents.analysis.scoring import Score, score_financial, score_technical
from stock_agents.config import Config, ScoringConfig, load_config
from stock_agents.data.common import NEW_YORK
from stock_agents.data.fundamentals import (
    FundamentalsDataError,
    FundamentalsProvider,
    SecFundamentalsProvider,
)
from stock_agents.data.prices import PriceDataError, PriceProvider, YahooPriceProvider


def technical_score(
    ticker: str, as_of: date, prices: PriceProvider, config: ScoringConfig
) -> Score:
    return score_technical(adjust_prices(prices.get_prices(ticker, as_of)), config.technical)


def financial_score(
    ticker: str,
    as_of: date,
    prices: PriceProvider,
    fundamentals: FundamentalsProvider,
    config: ScoringConfig,
) -> Score:
    traded = prices.get_prices(ticker, as_of)
    quarters = fundamentals.get_fundamentals(ticker, as_of)
    history = pe_history(ticker, traded, as_of, fundamentals, config.pe_history_months)
    return score_financial(quarters, traded, history, config)


def pe_history(
    ticker: str,
    traded: pd.DataFrame,
    as_of: date,
    fundamentals: FundamentalsProvider,
    months: int,
) -> list[float]:
    """P/E on the last trading day of each finished month, using only earnings filed by then.

    Months without a usable P/E, for example after a loss, are left out.
    """
    days = traded.index.to_series()
    month_ends = days.groupby(days.dt.to_period("M")).max()
    this_month = pd.Timestamp(as_of).to_period("M")
    wanted = month_ends[(month_ends.index < this_month) & (month_ends.index >= this_month - months)]
    history = []
    for day in wanted:
        try:
            quarters = fundamentals.get_fundamentals(ticker, day.date())
        except FundamentalsDataError:
            continue  # nothing had been filed yet
        pe = price_to_earnings(quarters, traded.loc[:day])
        if pe is not None:
            history.append(pe)
    return history


def format_score(title: str, score: Score) -> str:
    total = "n/a" if score.score is None else f"{score.score:+.2f}"
    lines = [f"  {title:<10} score {total}  confidence {score.confidence:.2f}"]
    for signal in score.signals:
        points = "n/a" if signal.points is None else f"{signal.points:+d}"
        values = ", ".join(
            f"{name}={'missing' if value is None else format(value, ',.3f')}"
            for name, value in signal.values.items()
        )
        lines.append(f"    {points:>3}  {signal.name:<17} {values}")
    return "\n".join(lines)


def report(ticker: str, as_of: date, config: Config) -> str:
    """Both scores as text. One failing does not hide the other."""
    prices = YahooPriceProvider(config.data.cache_path, config.data.price_start)
    fundamentals = SecFundamentalsProvider(config.data.cache_path, config.data.predecessor_ciks)
    calculations = {
        "technical": lambda: technical_score(ticker, as_of, prices, config.scoring),
        "financial": lambda: financial_score(ticker, as_of, prices, fundamentals, config.scoring),
    }
    parts = [ticker]
    for title, calculate in calculations.items():
        try:
            parts.append(format_score(title, calculate()))
        except (PriceDataError, FundamentalsDataError) as error:
            parts.append(f"  {title:<10} FAILED: {error}")
    return "\n".join(parts)


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tickers", nargs="*", default=config.demo_tickers)
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(NEW_YORK).date(), metavar="DATE"
    )
    args = parser.parse_args()
    print(f"Scores as of {args.as_of}. Educational project, not financial advice.\n")
    for ticker in args.tickers:
        print(report(ticker, args.as_of, config), end="\n\n")


if __name__ == "__main__":
    main()
