"""Structured-output and speed test for local model profiles (SPEC.md section 7).

Usage: python -m evals.structured_output local local_small
Models run one at a time because they share one GPU. Results go to evals/results/.
"""

import argparse
import json
import statistics
import time
from pathlib import Path

import ollama
import yaml
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from stock_agents import schemas
from stock_agents.config import OllamaProfile, load_config
from stock_agents.llm import build_model
from stock_agents.structured import StructuredOutputError, generate_structured

EVALS_DIR = Path(__file__).parent
PASS_MARK = 0.95


def load_cases() -> list[tuple[type[BaseModel], str]]:
    raw = yaml.safe_load((EVALS_DIR / "structured_output_prompts.yaml").read_text(encoding="utf-8"))
    return [
        (getattr(schemas, name), f"{raw['instructions'][name]}\n\n{text}")
        for name, texts in raw["inputs"].items()
        for text in texts
    ]


def run_case(model: BaseChatModel, schema: type[BaseModel], prompt: str) -> dict:
    start = time.perf_counter()
    try:
        result = generate_structured(model, schema, prompt)
        outcome = {"attempts": result.attempts, "answer": result.value.model_dump()}
    except StructuredOutputError as error:
        outcome = {"attempts": None, "error": str(error)}
    seconds = round(time.perf_counter() - start, 2)
    return {"schema": schema.__name__, "prompt": prompt, "seconds": seconds, **outcome}


def summarise(cases: list[dict]) -> dict:
    seconds = [case["seconds"] for case in cases]
    valid = sum(case["attempts"] is not None for case in cases) / len(cases)
    return {
        "cases": len(cases),
        "valid_first_try": sum(case["attempts"] == 1 for case in cases) / len(cases),
        "valid_after_retry": valid,
        "passed": valid >= PASS_MARK,
        "median_seconds": round(statistics.median(seconds), 2),
        "max_seconds": max(seconds),
    }


def gpu_share(client: ollama.Client, model_name: str) -> float | None:
    """Fraction of the loaded model held in GPU memory, as shown by `ollama ps`."""
    for loaded in client.ps().models:
        if loaded.model == model_name and loaded.size:
            return round((loaded.size_vram or 0) / loaded.size, 3)
    return None


def evaluate(name: str, profile: OllamaProfile) -> dict:
    client = ollama.Client(host=profile.base_url)
    model = build_model(profile)
    start = time.perf_counter()
    model.invoke("Reply with OK.")  # load the model first, so load time is not in the averages
    load_seconds = round(time.perf_counter() - start, 2)
    cases = [run_case(model, schema, prompt) for schema, prompt in load_cases()]
    summary = {
        "profile": name,
        **profile.model_dump(),
        **summarise(cases),
        "load_seconds": load_seconds,
        "gpu_share": gpu_share(client, profile.model),
    }
    client.generate(model=profile.model, keep_alive=0)  # free the GPU for the next model
    return {"summary": summary, "cases": cases}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", nargs="+")
    names = parser.parse_args().profiles
    profiles = load_config().models.profiles
    for name in names:
        profile = profiles[name]
        if not isinstance(profile, OllamaProfile):
            parser.error(f"{name} is not a local model")
        report = evaluate(name, profile)
        path = EVALS_DIR / "results" / f"structured_output_{name}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report["summary"]), flush=True)


if __name__ == "__main__":
    main()
