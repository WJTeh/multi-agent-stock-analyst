"""Test the judge on fixed cases: `python -m evals.judge PROFILE [--debate PROFILE]`.

SPEC.md section 7 asks for a stable adjustment: 10 cases, 5 runs each, at most 0.05 apart. A fixed
model repeats itself on the same prompt, so each run changes the order of the evidence, and the
random seed if the model has one. The direction is also compared with the expected one.

The bull and bear cases are fixed too, unless --debate names a model to write new ones.
"""

import argparse
import json
import random
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import yaml

from stock_agents.agents.debate import bear, bull, decide
from stock_agents.agents.describe import EFFECT
from stock_agents.analysis.scoring import clip, recommend
from stock_agents.config import PROJECT_ROOT, Config, OllamaProfile, ScoringConfig, load_config
from stock_agents.llm import build_model
from stock_agents.schemas import AnalysisState, AnalystReport, Evidence

CASES = Path(__file__).with_name("judge_cases.yaml")
RUNS = 5
MAX_SPREAD = 0.05  # SPEC.md section 7
DIRECTION_PASS_MARK = 0.80  # chosen before the first run; the spec has no mark for this
WORDS = {1: "higher", 0: "none", -1: "lower"}


def load_cases() -> list[dict]:
    return yaml.safe_load(CASES.read_text(encoding="utf-8"))


def build_state(case: dict, run: int) -> AnalysisState:
    """The first run keeps the usual order. The others shuffle it in a repeatable way."""
    evidence = [
        Evidence(id=id_, text=text, points=read_points(text))
        for id_, text in case["evidence"].items()
    ]
    if run:
        random.Random(run).shuffle(evidence)
    return {
        "ticker": "TEST",
        "as_of": date(2026, 12, 22),
        "base_score": case["base_score"],
        "bull_case": case["bull_case"],
        "bear_case": case["bear_case"],
        "reports": [AnalystReport(analyst="technical", status="ok", evidence=evidence)],
    }


def read_points(text: str) -> int | None:
    """The debate checks need the points, which the cases give only in words."""
    found = [points for points, word in EFFECT.items() if f"Effect on score: {word}." in text]
    return found[0] if found else None


def write_debate(case: dict, profile: str, config: Config) -> dict:
    """The case with new bull and bear texts, made in the same way as in the graph."""
    model = build_model(config.models.profiles[profile])
    runtime = SimpleNamespace(context=SimpleNamespace(config=config, get_model=lambda role: model))
    state = build_state(case, 0)
    for node in (bull, bear):
        state |= node(state, runtime)
    if not (state["bull_case"] and state["bear_case"]):
        raise RuntimeError(f"{case['name']}: {state['judge_reason']}")
    return case | {"bull_case": state["bull_case"], "bear_case": state["bear_case"]}


def summarise_case(case: dict, adjustments: list[float], scoring: ScoringConfig) -> dict:
    base = case["base_score"]
    directions = [WORDS[(value > 0) - (value < 0)] for value in adjustments]
    spread = round(max(adjustments) - min(adjustments), 9)
    return {
        "name": case["name"],
        "expected": case["expected"],
        "adjustments": adjustments,
        "spread": spread,
        "stable": spread <= MAX_SPREAD,
        "right_direction": sum(word == case["expected"] for word in directions),
        "base_recommendation": recommend(base, scoring),
        "recommendations": [recommend(clip(base + value, 1), scoring) for value in adjustments],
    }


def summarise(cases: list[dict]) -> dict:
    def share_right(wanted: bool) -> float:
        group = [case for case in cases if (case["expected"] == "none") is wanted]
        total = sum(len(case["adjustments"]) for case in group)
        return sum(case["right_direction"] for case in group) / total

    clear, none = share_right(False), share_right(True)
    stable = sum(case["stable"] for case in cases)
    return {
        "stable_cases": stable,
        "cases": len(cases),
        "passed_stability": stable == len(cases),
        "right_when_filings_matter": clear,
        "right_when_none_is_expected": none,
        "passed_direction": min(clear, none) >= DIRECTION_PASS_MARK,
    }


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=config.models.profiles)
    parser.add_argument("--debate", choices=config.models.profiles, help="write new cases")
    args = parser.parse_args()
    name = args.profile
    profile, scoring = config.models.profiles[name], config.scoring
    started, results = time.perf_counter(), []
    for case in load_cases():
        if args.debate:
            case = write_debate(case, args.debate, config)
        answers = []
        for run in range(RUNS):
            if isinstance(profile, OllamaProfile):
                profile = profile.model_copy(update={"seed": run + 1})
            answers.append(decide(build_state(case, run), build_model(profile), scoring))
        result = summarise_case(case, [adjustment for adjustment, _ in answers], scoring)
        texts = {side: case[side] for side in ("bull_case", "bear_case")}
        results.append(result | texts | {"reasons": [reason for _, reason in answers]})
        print(f"{case['name']}: expected {case['expected']}, got {result['adjustments']}")
    summary = summarise(results) | {"seconds": round(time.perf_counter() - started, 1)}
    suffix = f"_debate_{args.debate}" if args.debate else ""
    path = PROJECT_ROOT / "evals" / "results" / f"judge_{name}{suffix}.json"
    path.write_text(json.dumps({"summary": summary, "cases": results}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
