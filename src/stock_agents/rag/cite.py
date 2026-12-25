"""Answer from filings: `python -m stock_agents.rag.cite TICKER "QUESTION" [--as-of DATE]`."""

import argparse
import sys
from datetime import date, datetime

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from stock_agents.config import load_config
from stock_agents.data.common import NEW_YORK
from stock_agents.llm import get_model
from stock_agents.rag.grade import find_relevant, format_passages
from stock_agents.rag.retrieve import Passage, retrieve
from stock_agents.rag.store import CpuEmbeddings, CpuReranker, open_store
from stock_agents.structured import generate_structured

ANSWER_PROMPT = """\
Answer the question using only these passages from the SEC filings of {ticker}.

Question: {question}

{passages}

Rules:
- Write at most 4 short claims. Each must be stated in the passages you cite for it.
- Copy numbers exactly and say which period they are for. Do not calculate new numbers.
- For a change, say what it is compared with, such as the year before or the previous quarter.
- If an amount is the effect of one factor, name the factor. Do not present it as the total change.
- Cite passages by their exact id.
- Do not use other knowledge.

First decide `answerable`. It is true if the passages answer the question fully or in part. It is
false if they only cover the same topic, or a different company, place, product or measure than the
question asks for. If it is false, return no claims."""


class Claim(BaseModel):
    text: str = Field(min_length=1)
    chunk_ids: list[str] = Field(min_length=1)


class DraftAnswer(BaseModel):
    """What the LLM writes. Its citations have not been checked yet."""

    answerable: bool  # first, so that the model decides before it writes
    claims: list[Claim]


class Answer(BaseModel):
    """Every citation in `claims` was retrieved. No claims means the filings gave no answer."""

    claims: list[Claim]
    rejected: list[Claim] = []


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
    return check_citations(draft.claims, passages)


def check_citations(claims: list[Claim], passages: list[Passage]) -> Answer:
    """Reject a whole claim if any of its citations was not retrieved.

    This proves that the source exists, not that it supports the claim.
    """
    retrieved = {passage.chunk_id for passage in passages}
    valid = [claim for claim in claims if retrieved.issuperset(claim.chunk_ids)]
    rejected = [claim for claim in claims if not retrieved.issuperset(claim.chunk_ids)]
    return Answer(claims=valid, rejected=rejected)


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument("question")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(NEW_YORK).date(), metavar="DATE"
    )
    args = parser.parse_args()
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
    answer = answer_question(
        args.question, args.ticker, found.passages, get_model("qa_agent", config)
    )
    for search in found.searches[1:]:
        print(f"Searched again for: {search}")
    if not answer.claims:
        print("The indexed filings do not answer this question.")
    for claim in answer.claims:
        print(f"- {claim.text} [{', '.join(claim.chunk_ids)}]")
    for claim in answer.rejected:
        print(f"REJECTED, cites a passage that was not retrieved: {claim.text}")
    cited = {id_ for claim in answer.claims for id_ in claim.chunk_ids}
    for passage in found.passages:
        if passage.chunk_id in cited:
            print(f"\n[{passage.chunk_id}] {passage.section}, filed {passage.filed_at}")
            print(passage.url)


if __name__ == "__main__":
    main()
