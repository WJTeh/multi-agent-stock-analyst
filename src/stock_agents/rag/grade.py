"""Keep only passages that help answer the question, and search again if there are none."""

from collections.abc import Callable

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from stock_agents.rag.retrieve import Passage
from stock_agents.structured import generate_structured

GRADE_PROMPT = """\
You check search results from the SEC filings of {ticker}.

Question: {question}

{passages}

List the IDs of the passages that state at least part of the answer.
Leave out a passage that is only on the same topic, or that is about a different company, place,
product or measure than the question asks for. If no passage states any of the answer, return an
empty list. That is a normal result."""

REWRITE_PROMPT = """\
A search of the SEC filings of {ticker} found nothing useful for this question:
{question}

Searches already tried:
{tried}

Write one different search of at most 12 words that asks for the same information, using words that
a company would use in its filings. Do not answer the question."""


class Grade(BaseModel):
    relevant_ids: list[str]


class Rewrite(BaseModel):
    search: str = Field(min_length=1)


class SearchResult(BaseModel):
    """`passages` is empty if nothing relevant was found. `searches` starts with the question."""

    passages: list[Passage]
    searches: list[str]


def find_relevant(
    question: str,
    ticker: str,
    search: Callable[[str], list[Passage]],
    model: BaseChatModel,
    max_rewrites: int,
) -> SearchResult:
    """Search, grade, and rewrite the search at most `max_rewrites` times."""
    searches = [question]
    while True:
        passages = search(searches[-1])
        if not passages:  # nothing is indexed, so other words cannot help
            return SearchResult(passages=[], searches=searches)
        # Always grade against the original question, so that a rewrite cannot change its meaning.
        relevant = grade(question, ticker, passages, model)
        if relevant or len(searches) > max_rewrites:
            return SearchResult(passages=relevant, searches=searches)
        searches.append(rewrite(question, ticker, searches, model))


def grade(
    question: str, ticker: str, passages: list[Passage], model: BaseChatModel
) -> list[Passage]:
    prompt = GRADE_PROMPT.format(
        ticker=ticker, question=question, passages=format_passages(passages)
    )
    relevant = set(generate_structured(model, Grade, prompt).value.relevant_ids)
    return [passage for passage in passages if passage.chunk_id in relevant]


def rewrite(question: str, ticker: str, tried: list[str], model: BaseChatModel) -> str:
    prompt = REWRITE_PROMPT.format(
        ticker=ticker, question=question, tried="\n".join(f"- {search}" for search in tried)
    )
    return generate_structured(model, Rewrite, prompt).value.search


def format_passages(passages: list[Passage]) -> str:
    return "\n\n".join(
        f'<passage id="{p.chunk_id}" form="{p.form}" section="{p.section}" {_dates(p)}>\n'
        f"{p.text}\n</passage>"
        for p in passages
    )


def _dates(passage: Passage) -> str:
    filed = f'filed="{passage.filed_at}"'
    if passage.form == "8-K":  # its `period_end` is the day of the announcement
        return filed
    return f'period_end="{passage.period_end}" {filed}'
