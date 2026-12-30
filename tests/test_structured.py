import json

import pytest
from fake_model import fake

from evals.structured_output import load_cases, summarise
from stock_agents.schemas import JudgeDecision
from stock_agents.structured import StructuredOutputError, generate_structured

VALID = json.dumps({"reason": "Growth", "evidence_ids": ["F1"], "direction": "higher", "size": 0.1})
NO_EVIDENCE = json.dumps(
    {"reason": "Growth", "evidence_ids": [], "direction": "higher", "size": 0.1}
)


def test_valid_answer_needs_one_attempt():
    result = generate_structured(fake(VALID), JudgeDecision, "Judge this")
    assert (result.value.size, result.attempts) == (0.1, 1)


def test_invalid_answer_is_retried_with_the_error():
    model = fake(NO_EVIDENCE, VALID)
    result = generate_structured(model, JudgeDecision, "Judge this")
    assert result.attempts == 2
    assert "evidence_ids" in model.seen[1][-1].content


def test_gives_up_after_one_retry():
    model = fake(NO_EVIDENCE, "not json", VALID)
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
