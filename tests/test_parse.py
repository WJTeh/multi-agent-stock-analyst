"""Token counts are word counts here, so limits are easy to check by hand."""

import pytest

from stock_agents.rag.parse import Block, extract_blocks, parse_filing, split_chunks, split_sections

LONG = "word " * 70


def words(text: str) -> int:
    return len(text.split())


def p(*texts: str) -> str:
    return "".join(f"<p>{text}</p>" for text in texts)


def sections(html: str) -> list[tuple[str, str]]:
    found = split_sections(extract_blocks(html), words)
    return [(name, " ".join(block.text for block in blocks)) for name, blocks in found]


def test_only_wanted_sections_are_kept():
    html = p(
        "Item 1. Business 3",  # table of contents
        "Item 1A. Risk Factors 9",
        "Item 7. Management\u2019s Discussion and Analysis of Financial Condition 20",
        "Item 8. Financial Statements 30",
        "ITEM 1.BUSINESS",
        "business " + LONG,
        "Item 1A \u2013 Risk factors",
        "risk " + LONG,
        "Item 1B. Unresolved Staff Comments",
        "comments " + LONG,
        "Item 7. Management\u2019s Discussion and Analysis of Financial Condition",
        "analysis " + LONG,
        "Item 7A. Quantitative and Qualitative Disclosures",
        "market " + LONG,
    )
    found = sections(html)
    assert [name for name, _ in found] == ["Business", "Risk Factors", "MD&A"]
    assert [text.split()[0] for _, text in found] == ["business", "risk", "analysis"]


def test_page_headers_and_cross_references_do_not_end_a_section():
    html = p(
        "Item 1A. Risk Factors",
        "first " + LONG,
        "12",
        "Item 1A",
        "Item 7 of this report describes our results.",
        "last",
    )
    [(name, text)] = sections(html)
    assert name == "Risk Factors"
    assert text.endswith("Item 7 of this report describes our results. last")
    assert " 12 " not in text


def test_exxon_style_analysis_at_the_back_is_found():
    title = (
        "MANAGEMENT\u2019S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS"
    )
    html = p(
        f"ITEM 7. {title}",
        "Reference is made to the Financial Section.",
        "ITEM 8. FINANCIAL STATEMENTS",
        "statements " + LONG,
        title,
        "analysis " + LONG,
        title,  # repeated on every page
        "more",
        "MANAGEMENT\u2019S REPORT ON INTERNAL CONTROL OVER FINANCIAL REPORTING",
        "controls " + LONG,
    )
    [(name, text)] = sections(html)
    assert name == "MD&A"
    assert text.startswith("analysis") and text.endswith("more")


def test_hidden_data_is_removed_and_loose_text_is_kept():
    html = (
        "<ix:header>hidden facts</ix:header><div style='display: none'>secret</div>"
        "<div>Net <span>sales</span> grew<br/>fast<p>Second</p>tail</div>"
    )
    assert [block.text for block in extract_blocks(html)] == [
        "Net sales grew fast",
        "Second",
        "tail",
    ]


def test_table_cells_are_joined_and_header_rows_counted():
    html = """<table>
      <tr><td></td><td>2026</td><td></td><td>2025</td></tr>
      <tr><td>Revenue</td><td>$</td><td>1,200</td><td>(300</td><td>)</td></tr>
      <tr><td>Margin</td><td>12.5</td><td>%</td><td>\u2014</td></tr></table>"""
    [table] = extract_blocks(html)
    assert table.rows == ("2026 | 2025", "Revenue | $1,200 | (300)", "Margin | 12.5% | \u2014")
    assert table.header_rows == 1


def test_bullet_point_tables_become_text():
    html = "<table><tr><td>\u2022</td><td>Lower costs</td></tr></table>"
    assert extract_blocks(html) == [Block(("\u2022 Lower costs",))]


def test_chunks_respect_the_limit_and_overlap():
    blocks = [Block((f"{name} " + "x " * 5 + "end",)) for name in "abcd"]  # 7 words each
    chunks = split_chunks(blocks, words, max_tokens=16, overlap=7)
    assert all(words(chunk) <= 16 for chunk in chunks)
    assert [[line[0] for line in chunk.splitlines()] for chunk in chunks] == [
        ["a", "b"],
        ["b", "c"],
        ["c", "d"],
    ]


def test_long_table_is_split_by_rows_with_its_header_repeated():
    rows = tuple(f"row{number} | 1 | 2" for number in range(6))  # 5 words each
    table = Block(("Name | 2026 | 2025", *rows), header_rows=1)
    chunks = split_chunks([table], words, max_tokens=16, overlap=0)
    assert all(chunk.startswith("Name | 2026 | 2025\n") for chunk in chunks)
    assert [line for chunk in chunks for line in chunk.splitlines()[1:]] == list(rows)


def test_long_paragraph_is_split_without_losing_words():
    text = "One two three. " * 5 + "word " * 30 + "end."
    chunks = split_chunks([Block((text,))], words, max_tokens=10, overlap=0)
    assert all(words(chunk) <= 10 for chunk in chunks)
    assert " ".join(chunks).split() == text.split()


@pytest.mark.parametrize("html", ["", p("Item 8. Financial Statements", LONG)])
def test_report_without_wanted_sections_gives_no_chunks(html):
    assert parse_filing(html, "10-K", words, 40, 10) == []


def test_press_release_is_one_section():
    chunks = parse_filing(p("Record quarter", LONG), "8-K", words, 40, 10)
    assert {chunk.section for chunk in chunks} == {"Earnings Release"}
