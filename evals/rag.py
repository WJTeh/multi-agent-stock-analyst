"""Filing search and answer test (SPEC.md section 5).

Usage: python -m evals.rag [--questions NAME] [--keep N] [--answers-with METHOD]
Compares the three retrieval setups on a question file, then answers every question with one of
them. Results go to evals/results/. The .md file lists every claim next to the passages it cites,
because only a person can judge whether they support it.
"""

import argparse
import json
import statistics
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import get_args

import yaml
from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, ConfigDict, model_validator

from stock_agents.config import load_config
from stock_agents.llm import build_model, get_model
from stock_agents.rag.cite import answer_question
from stock_agents.rag.grade import find_relevant
from stock_agents.rag.retrieve import Method, Passage, retrieve
from stock_agents.rag.store import CpuEmbeddings, CpuReranker, open_store
from stock_agents.structured import StructuredOutputError

EVALS_DIR = Path(__file__).parent
SECTION_TARGET = 0.8
DECLINED_TARGET = 0.8  # share of the unanswerable questions: 4 of 5 in SPEC.md

Search = Callable[[str], list[Passage]]


class Question(BaseModel):
    """Has no sections if the filings cannot answer it."""

    model_config = ConfigDict(extra="forbid")

    id: str
    ticker: str
    question: str
    answer: str
    sections: list[str] = []
    evidence: list[str] = []

    @model_validator(mode="after")
    def evidence_comes_with_sections(self):
        if bool(self.sections) != bool(self.evidence):
            raise ValueError("give both sections and evidence, or neither")
        return self

    @property
    def answerable(self) -> bool:
        return bool(self.sections)


def load_questions(name: str = "rag_questions") -> tuple[date, list[Question]]:
    raw = yaml.safe_load((EVALS_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    return raw["as_of"], [Question.model_validate(question) for question in raw["questions"]]


def check_search(question: Question, search: Search) -> dict:
    start = time.perf_counter()
    passages = search(question.question)
    ids = [passage.chunk_id for passage in passages]
    return {
        "id": question.id,
        "seconds": round(time.perf_counter() - start, 2),
        "retrieved": ids,
        "section_found": any(passage.section in question.sections for passage in passages),
        "evidence_found": any(id_ in question.evidence for id_ in ids),
    }


def summarise_search(cases: list[dict]) -> dict:
    section = share(case["section_found"] for case in cases)
    return {
        "questions": len(cases),
        "section_found": section,
        "evidence_found": share(case["evidence_found"] for case in cases),
        "median_seconds": statistics.median(case["seconds"] for case in cases),
        "passed": section >= SECTION_TARGET,
    }


def check_answer(
    question: Question, search: Search, models: tuple[BaseChatModel, BaseChatModel], rewrites: int
) -> dict:
    """`models` holds the grader and the answerer."""
    seen: dict[str, Passage] = {}

    def recorded_search(text: str) -> list[Passage]:
        passages = search(text)
        seen.update({passage.chunk_id: passage for passage in passages})
        return passages

    grader, answerer = models
    case = {"id": question.id, "answerable": question.answerable, "question": question.question}
    start = time.perf_counter()
    try:
        found = find_relevant(question.question, question.ticker, recorded_search, grader, rewrites)
        answer = answer_question(question.question, question.ticker, found.passages, answerer)
    except StructuredOutputError as error:
        return {**case, "outcome": "failed", "error": str(error)}
    kept = {passage.chunk_id for passage in found.passages}
    retrieved_evidence = seen.keys() & set(question.evidence)
    return {
        **case,
        "outcome": "answered" if answer.claims else "declined",
        "seconds": round(time.perf_counter() - start, 2),
        "expected": question.answer,
        "searches": found.searches,
        "evidence_retrieved": sorted(retrieved_evidence),
        "evidence_dropped_by_grader": sorted(retrieved_evidence - kept),
        "evidence_cited": any(
            id_ in question.evidence for claim in answer.claims for id_ in claim.chunk_ids
        ),
        "claims": [claim.model_dump() for claim in answer.claims],
        "rejected": [claim.model_dump() for claim in answer.rejected],
        "passages": {id_: seen[id_].text for id_ in sorted(kept)},
    }


def summarise_answers(cases: list[dict]) -> dict:
    answerable = [case for case in cases if case["answerable"]]
    unanswerable = [case for case in cases if not case["answerable"]]
    finished = [case for case in cases if case["outcome"] != "failed"]
    declined = sum(case["outcome"] == "declined" for case in unanswerable)
    return {
        "answered": sum(case["outcome"] == "answered" for case in answerable),
        "wrongly_declined": sum(case["outcome"] == "declined" for case in answerable),
        "failed": len(cases) - len(finished),
        "answerable_questions": len(answerable),
        "correctly_declined": declined,
        "unanswerable_questions": len(unanswerable),
        "evidence_cited": sum(case.get("evidence_cited", False) for case in answerable),
        "evidence_retrieved": sum(bool(case.get("evidence_retrieved")) for case in answerable),
        "all_evidence_dropped_by_grader": sum(
            bool(case["evidence_retrieved"])
            and case["evidence_retrieved"] == case["evidence_dropped_by_grader"]
            for case in finished
        ),
        "claims": sum(len(case["claims"]) for case in finished),
        "rejected_claims": sum(len(case["rejected"]) for case in finished),
        "median_seconds": statistics.median(case["seconds"] for case in finished),
        "passed_declining": declined >= DECLINED_TARGET * len(unanswerable),
    }


def share(results) -> float:
    results = list(results)
    return round(sum(results) / len(results), 3)


def format_review(cases: list[dict]) -> str:
    """Markdown for the manual check: each claim, then the passages it cites."""
    lines = [
        "# Do the cited passages support each claim?",
        "",
        "Put `y` or `n` in the brackets. The target is at least 90% `y`.",
    ]
    for case in cases:
        lines += ["", f"## {case['id']}: {case['question']}", ""]
        lines.append(f"Expected: {case.get('expected', '')}  ")
        lines.append(f"Outcome: {case['outcome']}")
        claims = case.get("claims", [])
        lines += [""] + [f"- [ ] {c['text']} ({', '.join(c['chunk_ids'])})" for c in claims]
        for id_ in sorted({id_ for claim in claims for id_ in claim["chunk_ids"]}):
            lines += ["", f"**{id_}**", "", "```text", case["passages"][id_], "```"]
    return "\n".join(lines) + "\n"


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--answers-with", choices=get_args(Method), default="hybrid_rerank")
    parser.add_argument("--questions", default="rag_questions", help="file name without .yaml")
    parser.add_argument("--keep", type=int, default=config.rag.results, help="most passages kept")
    parser.add_argument(
        "--answer-profile", choices=config.models.profiles, help="model for the answer step only"
    )
    parser.add_argument("--first", type=int, help="run only the first questions, to test the cost")
    args = parser.parse_args()
    answerer = config.models.for_role("qa_agent")
    if args.answer_profile:
        answerer = config.models.profiles[args.answer_profile]
    # Built before the searches, so that a missing API key is reported at once.
    models = (get_model("retrieval_grader", config), build_model(answerer))
    answer_method = args.answers_with
    settings = config.rag.model_copy(update={"results": args.keep})

    as_of, questions = load_questions(args.questions)
    questions = questions[: args.first]
    store = open_store(config, CpuEmbeddings(config.rag.embedding_model, config.data.cache_path))
    rerank = CpuReranker(config.rag.reranker_model, config.data.cache_path)
    rerank("warm up", ["so that loading time is not measured"])

    def searcher(ticker: str, method: Method) -> Search:
        return lambda text: retrieve(text, ticker, as_of, store, rerank, settings, method)

    report: dict = {"as_of": str(as_of), "settings": settings.model_dump(), "retrieval": {}}
    for method in get_args(Method):
        cases = [check_search(q, searcher(q.ticker, method)) for q in questions if q.answerable]
        report["retrieval"][method] = {"summary": summarise_search(cases), "cases": cases}
        print(method, json.dumps(report["retrieval"][method]["summary"]), flush=True)

    answers = []
    with get_usage_metadata_callback() as usage:
        for question in questions:
            search = searcher(question.ticker, answer_method)
            answers.append(check_answer(question, search, models, config.rag.max_rewrites))
            print(f"  {question.id}: {answers[-1]['outcome']}", flush=True)
    summary = {
        "method": answer_method,
        "grader": config.models.for_role("retrieval_grader").model,
        "answerer": answerer.model,
        "tokens": usage.usage_metadata,  # per model
        **summarise_answers(answers),
    }
    print(json.dumps(summary))

    review = format_review(answers)
    for case in answers:
        case.pop("passages", None)  # already in the review file
    report["answers"] = {"summary": summary, "cases": answers}
    results = EVALS_DIR / "results"
    results.mkdir(exist_ok=True)
    name = f"{args.questions}_top{args.keep}_{answer_method}"
    if args.answer_profile:
        name += f"_{args.answer_profile}"
    if args.first:
        name += f"_first{args.first}"
    (results / f"{name}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (results / f"{name}.md").write_text(review, encoding="utf-8")


if __name__ == "__main__":
    main()
