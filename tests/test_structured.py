import json

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import RunnableLambda

from evals.structured_output import load_cases, summarise
from stock_agents.schemas import JudgeDecision
from stock_agents.structured import StructuredOutputError, generate_structured

VALID = json.dumps({"adjustment": 0.1, "reason": "Growth", "evidence_ids": ["F1"]})
TOO_BIG = json.dumps({"adjustment": 0.5, "reason": "Growth", "evidence_ids": ["F1"]})


class FakeModel(FakeMessagesListChatModel):
    """Returns fixed answers and records the messages it was sent."""

    seen: list = []

    def with_structured_output(self, schema, *, method, include_raw):
        assert (method, include_raw) == ("json_schema", True)
        parser = PydanticOutputParser(pydantic_object=schema)

        def call(messages):
            self.seen.append(list(messages))
            raw = self.invoke(messages)
            try:
                return {"raw": raw, "parsed": parser.invoke(raw), "parsing_error": None}
            except Exception as error:
                return {"raw": raw, "parsed": None, "parsing_error": error}

        return RunnableLambda(call)


def fake(*answers: str) -> FakeModel:
    return FakeModel(responses=[AIMessage(answer) for answer in answers], seen=[])


def test_valid_answer_needs_one_attempt():
    result = generate_structured(fake(VALID), JudgeDecision, "Judge this")
    assert (result.value.adjustment, result.attempts) == (0.1, 1)


def test_invalid_answer_is_retried_with_the_error():
    model = fake(TOO_BIG, VALID)
    result = generate_structured(model, JudgeDecision, "Judge this")
    assert result.attempts == 2
    assert "less than or equal to 0.15" in model.seen[1][-1].content


def test_gives_up_after_one_retry():
    model = fake(TOO_BIG, "not json", VALID)
    with pytest.raises(StructuredOutputError, match="JudgeDecision"):
        generate_structured(model, JudgeDecision, "Judge this")
    assert len(model.seen) == 2


def test_there_are_20_fixed_prompts():
    assert len(load_cases()) == 20


@pytest.mark.parametrize(("failures", "passed"), [(1, True), (2, False)])
def test_pass_mark_is_95_percent(failures, passed):
    attempts = [None] * failures + [2] + [1] * (19 - failures)
    summary = summarise([{"attempts": n, "seconds": 1.0} for n in attempts])
    assert summary["valid_first_try"] == (19 - failures) / 20
    assert summary["passed"] is passed
