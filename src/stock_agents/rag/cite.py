"""Answer from filings: `python -m stock_agents.rag.cite TICKER "QUESTION" [--as-of DATE]`."""

import argparse
import re
import sys
from datetime import date, datetime
from decimal import Decimal

from anthropic import APIConnectionError
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from stock_agents.config import load_config
from stock_agents.data.common import NEW_YORK
from stock_agents.llm import build_model, get_model
from stock_agents.rag.grade import find_relevant, format_passages
from stock_agents.rag.retrieve import Passage, retrieve
from stock_agents.rag.store import CpuEmbeddings, CpuReranker, open_store
from stock_agents.structured import generate_structured

ANSWER_PROMPT = """\
Answer the question using only these passages from the SEC filings of {ticker}.

Question: {question}

{passages}

Rules:
- The first claim must answer the question directly. If the question asks for an amount, give that
  amount for the period asked, not only how much it changed.
- Add at most 2 more short claims, and only if the question needs them, such as each cause it asks
  for. Leave out background, other periods and other measures.
- Each claim must be stated in the passages you cite for it.
- Copy numbers exactly and say which period they are for. Do not calculate new numbers.
- For a change, say what it is compared with, such as the year before or the previous quarter.
- If an amount is the effect of one factor, name the factor. Do not present it as the total change.
- Cite passages by their exact id.
- Do not use other knowledge.

First decide `answerable`. It is true if the passages answer the question fully or in part. It is
false if they only cover the same topic, or a different company, place, product or measure than the
question asks for. If it is false, return no claims."""


# Skips digits inside a word, such as the 2 in "Q2".
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


class Claim(BaseModel):
    text: str = Field(min_length=1)
    chunk_ids: list[str] = Field(min_length=1)


class RejectedClaim(Claim):
    reason: str


class DraftAnswer(BaseModel):
    """What the LLM writes. Its citations have not been checked yet."""

    answerable: bool  # first, so that the model decides before it writes
    claims: list[Claim]


class Answer(BaseModel):
    """`claims` passed the checks in code. If empty, there is no usable answer."""

    claims: list[Claim]
    rejected: list[RejectedClaim] = []


def answer_question(
    question: str, ticker: str, passages: list[Passage], model: BaseChatModel
) -> Answer:
    if not passages:
        return Answer(claims=[])
    prompt = ANSWER_PROMPT.format(
        ticker=ticker, question=question, passages=format_passages(passages)
    )
    draft = generate_structured(model, DraftAnswer, prompt).value
    if not draft.answerable:  # otherwise "this is not stated" can appear as a cited claim
        return Answer(claims=[])
    return check_claims(draft.claims, passages)


def check_claims(claims: list[Claim], passages: list[Passage]) -> Answer:
    """Reject a claim if a cited passage was not retrieved or does not contain its numbers.

    This cannot tell whether a number is used correctly, such as for the right period or sign.
    """
    retrieved = {passage.chunk_id: passage for passage in passages}
    answer = Answer(claims=[])
    for claim in claims:
        if reason := _problem(claim, retrieved):
            answer.rejected.append(RejectedClaim(**claim.model_dump(), reason=reason))
        else:
            answer.claims.append(claim)
    return answer


def _problem(claim: Claim, retrieved: dict[str, Passage]) -> str | None:
    if not retrieved.keys() >= set(claim.chunk_ids):
        return "cites a passage that was not retrieved"
    # The same text that the LLM saw, so the dates next to each passage count too.
    source = format_passages([retrieved[id_] for id_ in claim.chunk_ids])
    if missing := _numbers(claim.text) - _numbers(source):
        return f"numbers not in the cited passages: {', '.join(map(str, sorted(missing)))}"
    return None


def _numbers(text: str) -> set[Decimal]:
    """Compares values, so 1,628 equals 1628. Rounded or calculated numbers do not match."""
    return {Decimal(number.replace(",", "")) for number in NUMBER.findall(text)}


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument("question")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(NEW_YORK).date(), metavar="DATE"
    )
    parser.add_argument(
        "--answer-profile", choices=config.models.profiles, help="model that writes the answer"
    )
    args = parser.parse_args()
    if args.answer_profile:
        answerer = build_model(config.models.profiles[args.answer_profile])
    else:
        answerer = get_model("qa_agent", config)
    sys.stdout.reconfigure(errors="replace")  # some consoles cannot print every symbol
    cache_path = config.data.cache_path
    store = open_store(config, CpuEmbeddings(config.rag.embedding_model, cache_path))
    rerank = CpuReranker(config.rag.reranker_model, cache_path)

    found = find_relevant(
        args.question,
        args.ticker,
        lambda text: retrieve(text, args.ticker, args.as_of, store, rerank, config.rag),
        get_model("retrieval_grader", config),
        config.rag.max_rewrites,
    )
    try:
        answer = answer_question(args.question, args.ticker, found.passages, answerer)
    except APIConnectionError as error:
        sys.exit(
            f"{error}\n"
            "For the claude_code profile, first run: python -m stock_agents.claude_code_api"
        )
    for search in found.searches[1:]:
        print(f"Searched again for: {search}")
    if not answer.claims:
        print("The indexed filings do not answer this question.")
    for claim in answer.claims:
        print(f"- {claim.text} [{', '.join(claim.chunk_ids)}]")
    for claim in answer.rejected:
        print(f"REJECTED, {claim.reason}: {claim.text}")
    cited = {id_ for claim in answer.claims for id_ in claim.chunk_ids}
    for passage in found.passages:
        if passage.chunk_id in cited:
            print(f"\n[{passage.chunk_id}] {passage.section}, filed {passage.filed_at}")
            print(passage.url)


if __name__ == "__main__":
    main()
