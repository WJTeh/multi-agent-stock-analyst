import pytest

from evals.news_sentiment import read_labels, summarise


def test_labels_survive_the_encoding_that_excel_saves(tmp_path):
    path = tmp_path / "headlines.csv"
    path.write_bytes("label,ticker,headline,id\r\n-1,AAA,Profit – down,7\r\n".encode("cp1252"))
    assert read_labels(path) == {"AAA": {7: -1}}


def test_a_wrong_label_is_rejected(tmp_path):
    path = tmp_path / "headlines.csv"
    path.write_text("label,ticker,headline,id\n2,AAA,x,7\n", encoding="utf-8")
    with pytest.raises(ValueError, match="article 7"):
        read_labels(path)


def test_summary_counts_agreement_per_label():
    pairs = [(0, 0), (0, 0), (0, -1), (1, 1), (-1, 0)]
    summary = summarise([{"hand": hand, "model": model} for hand, model in pairs])
    assert summary["agreement"] == pytest.approx(0.6)
    assert summary["passed"] is False
    assert summary["always_neutral_agreement"] == pytest.approx(0.6)
    assert summary["agreement_by_hand_label"] == {
        "-1": 0,
        "0": pytest.approx(2 / 3),
        "1": 1,
    }
    assert summary["hand_model"]["0/-1"] == 1
    assert summary["mean_label"]["model"] == pytest.approx(0)
