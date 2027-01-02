"""Write calculated metrics as sentences, so the LLM never has to format or judge a number."""

from collections.abc import Callable

from stock_agents.analysis.scoring import Signal
from stock_agents.schemas import AnalysisState, AnalystReport, Evidence

EFFECT = {1: "positive", 0: "neutral", -1: "negative"}


def _compare(value: float, other: float) -> str:
    """Models sometimes compare two numbers wrongly, so code does it for them."""
    return "above" if value > other else "below" if value < other else "equal to"


def _trend(signal: Signal) -> str:
    close, short, long = (signal.values[name] for name in ("close", "sma50", "sma200"))
    order = {
        1: "the price is above the 50-day average, which is above the 200-day average",
        0: f"the price is {_compare(close, short)} the 50-day average and {_compare(close, long)} "
        "the 200-day average, which is not a clear trend",
        -1: "the price is below the 50-day average, which is below the 200-day average",
    }[signal.points]
    return (
        f"Trend: price {close:.2f}, 50-day average {short:.2f}, 200-day average {long:.2f}; {order}"
    )


def _simple(template: str) -> Callable[[Signal], str]:
    return lambda signal: template.format(signal.values[signal.name])


def _worded(template: str, up: str, down: str) -> Callable[[Signal], str]:
    """For values that mean little to a reader on their own, such as shares per day."""

    def describe(signal: Signal) -> str:
        value = signal.values[signal.name]
        return template.format(up if value > 0 else down if value < 0 else "flat")

    return describe


def _momentum(signal: Signal) -> str:
    """Names the dates: models wrote "the past five months" for a period that ended a month ago."""
    start, end = signal.period
    return f"Price change from {start} to {end}: {signal.values['momentum']:+.1%}"


def _rsi(signal: Signal) -> str:
    state = {1: "oversold", 0: "neither overbought nor oversold", -1: "overbought"}
    return f"RSI(14): {signal.values['rsi']:.1f}, {state[signal.points]}"


def _margin(signal: Signal) -> str:
    points = signal.values["margin_change"] * 100
    word = "rose" if points > 0 else "fell"
    return (
        f"Net margin, trailing 12 months: {word} by {abs(points):.1f} percentage points in a year"
    )


def _revenue(signal: Signal) -> str:
    growth = signal.values["revenue_growth"]
    word = "grew" if growth > 0 else "shrank"
    return f"Revenue, trailing 12 months: {word} by {abs(growth):.1%} in a year"


def _pe(signal: Signal) -> str:
    ratio = signal.values["pe_to_median"]
    return f"P/E: {ratio:.2f} times its own 5-year median, so {_compare(ratio, 1)} the median"


DESCRIBE: dict[str, Callable[[Signal], str]] = {
    "trend": _trend,
    "momentum": _momentum,
    "macd": _worded("MACD histogram: {}", "above zero", "below zero"),
    "rsi": _rsi,
    "obv": _worded("On-balance volume over 20 days: {}", "rising", "falling"),
    "revenue_growth": _revenue,
    "margin_change": _margin,
    "return_on_equity": _simple("Return on equity: {:.1%}"),
    "debt_to_equity": _simple("Debt / equity: {:.2f}"),
    "fcf_yield": _simple("Free cash flow yield: {:.1%}"),
    "pe_to_median": _pe,
}


def metric_evidence(signals: list[Signal], prefix: str) -> list[Evidence]:
    """One item per calculated signal. An ID always means the same metric, as in T2 = momentum."""
    return [
        Evidence(
            id=f"{prefix}{number}",
            text=f"{DESCRIBE[signal.name](signal)}. Effect on score: {EFFECT[signal.points]}.",
            points=signal.points,
        )
        for number, signal in enumerate(signals, start=1)
        if signal.points is not None
    ]


def missing_note(signals: list[Signal]) -> list[str]:
    missing = [signal.name.replace("_", " ") for signal in signals if signal.points is None]
    return [f"Not available: {', '.join(missing)}."] if missing else []


def in_order(reports: list[AnalystReport]) -> list[AnalystReport]:
    """In a fixed order, because the parallel analysts can finish in any order."""
    order = ("technical", "financial", "sentiment")
    return sorted(reports, key=lambda report: order.index(report.analyst))


def all_evidence(state: AnalysisState) -> list[Evidence]:
    return [item for report in in_order(state["reports"]) for item in report.evidence]


def format_evidence(evidence: list[Evidence]) -> str:
    return "\n".join(f"[{item.id}] {item.text}" for item in evidence)
