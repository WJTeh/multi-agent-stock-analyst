import json
from datetime import date

import pytest
from fake_model import fake

from stock_agents.rag.cite import Claim, answer_question, check_citations
from stock_agents.rag.grade import find_relevant, format_passages
from stock_agents.rag.retrieve import Passage
from stock_agents.structured import StructuredOutputError

QUESTION = "Why did margins fall?"


def passage(id_: str) -> Passage:
    return Passage(
        chunk_id=id_,
        text=f"Text of {id_}",
        form="10-Q",
        section="MD&A",
        period_end=date(2026, 3, 31),
        filed_at=date(2026, 5, 2),
        url="https://example.com/main.htm",
    )


PASSAGES = [passage("A-1"), passage("A-2")]


def graded(*ids: str) -> str:
    return json.dumps({"relevant_ids": ids})


def rewritten(search: str) -> str:
    return json.dumps({"search": search})


def drafted(*claims: tuple[str, list[str]], answerable: bool = True) -> str:
    listed = [{"text": text, "chunk_ids": ids} for text, ids in claims]
    return json.dumps({"answerable": answerable, "claims": listed})


def find(model, results=PASSAGES, max_rewrites=2):
    return find_relevant(QUESTION, "AAA", lambda text: results, model, max_rewrites)


def test_only_relevant_passages_are_kept():
    model = fake(graded("A-2", "INVENTED"))
    found = find(model)
    assert [p.chunk_id for p in found.passages] == ["A-2"]
    assert found.searches == [QUESTION]
    assert len(model.seen) == 1


def test_weak_results_lead_to_a_new_search():
    model = fake(graded(), rewritten("gross margin decrease"), graded("A-1"))
    searched = []

    def search(text):
        searched.append(text)
        return PASSAGES

    found = find_relevant(QUESTION, "AAA", search, model, 2)
    assert searched == found.searches == [QUESTION, "gross margin decrease"]
    assert [p.chunk_id for p in found.passages] == ["A-1"]
    # The second grading still uses the original question, not the rewritten search.
    last_prompt = model.seen[-1][0].content
    assert QUESTION in last_prompt and "gross margin decrease" not in last_prompt


def test_search_is_rewritten_at_most_twice():
    model = fake(graded(), rewritten("one"), graded(), rewritten("two"), graded(), rewritten("no"))
    found = find(model)
    assert (found.passages, found.searches) == ([], [QUESTION, "one", "two"])
    assert len(model.seen) == 5


def test_nothing_indexed_does_not_call_the_model():
    model = fake(graded())
    assert find(model, results=[]).passages == []
    assert answer_question(QUESTION, "AAA", [], model).claims == []
    assert model.seen == []


def test_citations_that_were_not_retrieved_are_rejected():
    good = Claim(text="Costs rose", chunk_ids=["A-1", "A-2"])
    invented = Claim(text="Sales fell", chunk_ids=["A-9"])
    half_invented = Claim(text="Prices fell", chunk_ids=["A-1", "A-9"])
    answer = check_citations([good, invented, half_invented], PASSAGES)
    assert answer.claims == [good]
    assert answer.rejected == [invented, half_invented]


def test_answer_keeps_only_claims_with_retrieved_sources():
    model = fake(drafted(("Costs rose", ["A-1"]), ("Sales fell", ["A-9"])))
    answer = answer_question(QUESTION, "AAA", PASSAGES, model)
    assert [claim.text for claim in answer.claims] == ["Costs rose"]
    assert [claim.text for claim in answer.rejected] == ["Sales fell"]
    assert all(p.text in model.seen[0][0].content for p in PASSAGES)


def test_refusal_never_becomes_a_cited_claim():
    model = fake(drafted(("The passages do not say", ["A-1"]), answerable=False))
    assert answer_question(QUESTION, "AAA", PASSAGES, model).claims == []


def test_claim_without_a_citation_is_invalid():
    model = fake(drafted(("Costs rose", [])), drafted(("Costs rose", [])))
    with pytest.raises(StructuredOutputError):
        answer_question(QUESTION, "AAA", PASSAGES, model)


def test_earnings_release_is_not_given_a_period_end():
    report = passage("A-1")
    release = report.model_copy(update={"form": "8-K"})
    assert 'period_end="2026-03-31" filed="2026-05-02"' in format_passages([report])
    assert "period_end" not in format_passages([release])
    assert 'filed="2026-05-02"' in format_passages([release])
