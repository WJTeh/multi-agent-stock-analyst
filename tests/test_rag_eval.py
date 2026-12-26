import json
from datetime import date

from fake_model import fake

from evals.rag import (
    Question,
    check_answer,
    check_search,
    format_review,
    load_questions,
    summarise_answers,
    summarise_search,
)
from stock_agents.rag.retrieve import Passage


def passage(id_: str, section: str = "MD&A") -> Passage:
    return Passage(
        chunk_id=id_,
        text=f"Text of {id_}",
        form="10-Q",
        section=section,
        period_end=date(2026, 3, 31),
        filed_at=date(2026, 5, 2),
        url="https://example.com/main.htm",
    )


def question(**changes) -> Question:
    values = {"id": "q", "ticker": "AAA", "question": "Why?", "answer": "Costs"}
    return Question(**values | {"sections": ["MD&A"], "evidence": ["A-1"]} | changes)


def answered(relevant: list[str], claims: list[dict], asked: Question) -> dict:
    model = fake(
        json.dumps({"relevant_ids": relevant}),
        json.dumps({"answerable": bool(claims), "claims": claims}),
    )
    return check_answer(asked, lambda text: [passage("A-1"), passage("A-2")], (model, model), 0)


def test_there_are_30_questions_and_5_cannot_be_answered():
    _, questions = load_questions()
    assert len({q.id for q in questions}) == 30
    assert sum(not q.answerable for q in questions) == 5
    assert all(id_.startswith(f"{q.ticker}-") for q in questions for id_ in q.evidence)


def test_later_question_sets_are_new_and_the_same_size():
    seen = {q.question for q in load_questions()[1]}
    for name in ("rag_questions_2", "rag_questions_3", "rag_questions_4"):
        questions = load_questions(name)[1]
        assert (len(questions), sum(not q.answerable for q in questions)) == (10, 2)
        assert not seen & {q.question for q in questions}
        seen |= {q.question for q in questions}


def test_right_section_is_not_enough_for_evidence():
    right = check_search(question(), lambda text: [passage("A-1")])
    section_only = check_search(question(), lambda text: [passage("A-9")])
    wrong = check_search(question(), lambda text: [passage("A-9", "Business")])
    summary = summarise_search([right, section_only, wrong])
    assert (summary["section_found"], summary["evidence_found"]) == (0.667, 0.333)
    assert not summary["passed"]


def test_answers_are_counted_by_outcome():
    claim = {"text": "Costs rose", "chunk_ids": ["A-1"]}
    invented = {"text": "Sales fell", "chunk_ids": ["A-9"]}
    impossible = question(sections=[], evidence=[])
    cases = [
        answered(["A-1"], [claim, invented], question()),
        answered(["A-2"], [], question()),  # the grader drops the evidence
        answered(["A-1"], [], impossible),
    ]
    summary = summarise_answers(cases)
    assert (summary["answered"], summary["wrongly_declined"]) == (1, 1)
    assert (summary["correctly_declined"], summary["evidence_cited"]) == (1, 1)
    assert summary["all_evidence_dropped_by_grader"] == 1
    assert (summary["claims"], summary["rejected_claims"]) == (1, 1)
    assert summary["passed_declining"]


def test_declining_target_is_four_in_five():
    impossible = question(sections=[], evidence=[])
    claim = {"text": "Costs rose", "chunk_ids": ["A-1"]}
    declined = answered(["A-1"], [], impossible)
    wrong = answered(["A-1"], [claim], impossible)
    assert summarise_answers([declined] * 4 + [wrong])["passed_declining"]
    assert not summarise_answers([declined] * 3 + [wrong] * 2)["passed_declining"]


def test_failed_model_calls_are_counted_not_hidden():
    model = fake("not json", "still not json")
    failed = check_answer(question(), lambda text: [passage("A-1")], (model, model), 0)
    ok = answered(["A-1"], [], question())
    assert summarise_answers([failed, ok])["failed"] == 1
    assert "failed" in format_review([failed])


def test_review_shows_each_claim_with_its_passage():
    claim = {"text": "Costs rose", "chunk_ids": ["A-1"]}
    review = format_review([answered(["A-1"], [claim], question())])
    assert "- [ ] Costs rose (A-1)" in review
    assert "Text of A-1" in review and "Text of A-2" not in review
