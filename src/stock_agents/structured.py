"""Get a validated Pydantic object from a chat model, with one retry."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel

MAX_ATTEMPTS = 2

T = TypeVar("T", bound=BaseModel)


class StructuredOutputError(RuntimeError):
    """The model gave no valid answer, even after seeing its error."""


@dataclass(frozen=True)
class StructuredResult(Generic[T]):
    value: T
    attempts: int


def generate_structured(
    model: BaseChatModel,
    schema: type[T],
    prompt: str,
    find_problem: Callable[[T], str | None] = lambda answer: None,
) -> StructuredResult[T]:
    """Ask for `schema`. If the answer is invalid, retry once with the error message.

    `find_problem` checks what a schema cannot, such as whether a cited ID exists.
    """
    # json_schema makes the provider constrain its output, instead of forcing a tool call.
    structured = model.with_structured_output(schema, method="json_schema", include_raw=True)
    messages: list[BaseMessage] = [HumanMessage(prompt)]
    error = "no answer"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        answer = structured.invoke(messages)
        if isinstance(answer["parsed"], schema):
            problem = find_problem(answer["parsed"])
            if problem is None:
                return StructuredResult(answer["parsed"], attempt)
            error = problem
        else:
            error = str(answer["parsing_error"] or "The answer was empty.")
        messages += [
            answer["raw"],
            HumanMessage(f"That answer was invalid:\n{error}\nReply again with valid JSON only."),
        ]
    raise StructuredOutputError(f"{schema.__name__}: {error}")
