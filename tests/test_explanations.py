from graph_fixtures import AS_OF

from evals.explanations import ai_texts, format_report, split_points
from stock_agents.graph import run_analysis


def test_sentences_are_split_from_the_ids_they_cite():
    text = "Revenue rose by 9.5 points. [F1, C1] The price fell. [T1]"
    expected = [("Revenue rose by 9.5 points.", ["F1", "C1"]), ("The price fell.", ["T1"])]
    assert split_points(text) == expected
    assert split_points("The evidence holds no case for this side.") == []


def test_every_ai_text_is_listed_with_its_evidence(graph, services):
    state = run_analysis(graph, "AAA", AS_OF, services)
    texts = ai_texts(state)
    assert list(texts) == [
        "Overview",
        "Bull",
        "Bear",
        "Judge",
        "Technical",
        "Financial",
        "Sentiment",
    ]
    assert all(split_points(text) for text in texts.values())
    review = format_report(state)
    assert review.startswith("## AAA, 2024-06-28: ")
    assert "- [ ] **Revenue grew by 100.0% on new stores.**\n  - F1: Revenue, trailing" in review
    assert "  - C1: Filing (10-Q for the period ended 2024-03-31): New stores" in review
