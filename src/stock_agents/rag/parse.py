"""Turn a filing's HTML into sections, and sections into chunks. No network access."""

import re
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

from bs4 import BeautifulSoup, NavigableString, Tag, XMLParsedAsHTMLWarning

Section = Literal["Business", "Risk Factors", "MD&A", "Earnings Release"]
CountTokens = Callable[[str], int]

BLOCK_TAGS = ["p", "div", "table", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "hr"]
SECTION_TITLES: dict[str, Section] = {
    "business": "Business",
    "risk factors": "Risk Factors",
    "management's discussion and analysis": "MD&A",
}
ITEM_HEADING = re.compile(r"(?:part [ivx]+\W*)?item ?\d+[abc]?\b[\s.:\u2013\u2014-]*(.*)", re.I)
# Exxon's Item 7 only refers to a section at the back, which has a title but no item number.
MDA_TITLE = re.compile(
    r"management's discussion and analysis of (?:financial condition and results of operations"
    r"|results of operations and financial condition)",
    re.I,
)
AFTER_MDA = re.compile(r"management's report on internal control", re.I)
PAGE_NOISE = re.compile(r"\d{1,3}|table of contents.*|.{0,60}form 10-[kq] ?\|? ?\d{1,3}", re.I)
MAX_HEADING_LENGTH = 200
# Less text than this is an entry in the table of contents or a reference to another page.
MIN_SECTION_TOKENS = 60
MAX_HEADER_ROWS = 4
NUMBER = re.compile(r"[$(\u2014-]*[\d,]*\.?\d+[)%]*")
YEAR = re.compile(r"(?:19|20)\d\d")


@dataclass(frozen=True)
class Block:
    """A paragraph, which has one row, or a table."""

    rows: tuple[str, ...]
    header_rows: int = 0

    @property
    def text(self) -> str:
        return "\n".join(self.rows)


@dataclass(frozen=True)
class Chunk:
    section: Section
    text: str


def parse_filing(
    html: str, form: str, count: CountTokens, max_tokens: int, overlap: int
) -> list[Chunk]:
    """All chunks of the wanted sections. An 8-K exhibit is a single section."""
    blocks = extract_blocks(html)
    if form == "8-K":
        sections: list[tuple[Section, list[Block]]] = [("Earnings Release", blocks)]
    else:
        sections = split_sections(blocks, count)
    return [
        Chunk(section, text)
        for section, content in sections
        for text in split_chunks(content, count, max_tokens, overlap)
    ]


# --- HTML to blocks ---


def extract_blocks(html: str) -> list[Block]:
    with warnings.catch_warnings():
        # Filings are XHTML. The HTML parser reads them well and tolerates errors.
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all(["ix:header", "script", "style", "title"]):
        tag.decompose()
    for tag in soup.find_all(style=re.compile(r"display:\s*none", re.I)):
        tag.decompose()
    for tag in soup.find_all("br"):
        tag.replace_with(" ")
    return [block for block in _walk(soup) if not PAGE_NOISE.fullmatch(block.text)]


def _walk(node: Tag) -> Iterator[Block]:
    inline: list[str] = []
    for child in node.children:
        if isinstance(child, Tag) and (child.name in BLOCK_TAGS or child.find(BLOCK_TAGS)):
            yield from _paragraph(inline)
            inline = []
            yield from _table(child) if child.name == "table" else _walk(child)
        elif isinstance(child, Tag):
            inline.append(child.get_text())
        elif type(child) is NavigableString:  # not a comment or a doctype
            inline.append(child)
    yield from _paragraph(inline)


def _paragraph(parts: list[str]) -> Iterator[Block]:
    text = _clean("".join(parts))
    if text:
        yield Block((text,))


def _table(table: Tag) -> Iterator[Block]:
    rows = []
    for row in table.find_all("tr"):
        if row.find_parent("table") is table:
            cells = [_clean(cell.get_text(" ")) for cell in row.find_all(["td", "th"])]
            if any(cells):
                rows.append(_join_cells([cell for cell in cells if cell]))
    if len(rows) <= 2 or all(len(row) == 1 for row in rows):  # layout, such as a bullet point
        yield from (Block((" ".join(row),)) for row in rows)
    else:
        yield Block(tuple(" | ".join(row) for row in rows), _count_header_rows(rows))


def _join_cells(cells: list[str]) -> list[str]:
    """Filings put "$", ")" and "%" in cells of their own. Attach them to their number."""
    joined: list[str] = []
    for cell in cells:
        if joined and (re.fullmatch(r"[)%]+", cell) or re.fullmatch(r"[$(]+", joined[-1])):
            joined[-1] += cell
        else:
            joined.append(cell)
    return joined


def _count_header_rows(rows: list[list[str]]) -> int:
    """The rows before the first one with figures. Years count as column titles."""
    for index, row in enumerate(rows[: MAX_HEADER_ROWS + 1]):
        if any(NUMBER.fullmatch(cell) and not YEAR.fullmatch(cell) for cell in row):
            return index
    return 0


def _clean(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


# --- blocks to sections ---


def split_sections(blocks: list[Block], count: CountTokens) -> list[tuple[Section, list[Block]]]:
    sections: list[tuple[Section, list[Block]]] = []
    current: Section | None = None
    for block in blocks:
        is_heading, section = _read_heading(block, current)
        if not is_heading:
            if current is not None:
                sections[-1][1].append(block)
        elif section != current:
            current = section
            if section is not None:
                sections.append((section, []))
    return [
        (section, content)
        for section, content in sections
        if sum(count(block.text) for block in content) >= MIN_SECTION_TOKENS
    ]


def _read_heading(block: Block, current: Section | None) -> tuple[bool, Section | None]:
    """Whether this is a heading, and the section after it (None if it is not one we keep)."""
    if len(block.rows) > 1 or len(block.text) > MAX_HEADING_LENGTH:
        return False, current
    if match := ITEM_HEADING.fullmatch(block.text):
        title = match.group(1)
        if not title:
            return True, current  # Microsoft repeats "Item 1A" at the top of every page
        if title[0].islower():
            return False, current  # a sentence, such as "Item 7 of this report ..."
        for start, section in SECTION_TITLES.items():
            if title.lower().startswith(start):
                return True, section
        return True, None
    if MDA_TITLE.fullmatch(block.text):
        return True, "MD&A"
    if current == "MD&A" and AFTER_MDA.match(block.text):
        return True, None
    return False, current


# --- sections to chunks ---


def split_chunks(
    blocks: list[Block], count: CountTokens, max_tokens: int, overlap: int
) -> list[str]:
    """Fill chunks with whole blocks. Only a block over the limit is split.

    Each chunk starts with the end of the one before, up to `overlap` tokens, so a table
    usually keeps the sentence that introduces it.
    """
    chunks: list[str] = []
    current: list[str] = []
    is_new = False  # whether `current` holds more than overlap
    for piece in (p for block in blocks for p in _split_block(block, count, max_tokens)):
        if is_new and count("\n".join([*current, piece])) > max_tokens:
            chunks.append("\n".join(current))
            current = _tail(current, count, overlap)
        while current and count("\n".join([*current, piece])) > max_tokens:
            current = current[1:]
        current.append(piece)
        is_new = True
    if is_new:
        chunks.append("\n".join(current))
    return chunks


def _tail(pieces: list[str], count: CountTokens, overlap: int) -> list[str]:
    tail: list[str] = []
    for piece in reversed(pieces):
        if count("\n".join([piece, *tail])) > overlap:
            break
        tail.insert(0, piece)
    return tail


def _split_block(block: Block, count: CountTokens, max_tokens: int) -> list[str]:
    if count(block.text) <= max_tokens:
        return [block.text]
    if len(block.rows) == 1:
        sentences = re.split(r"(?<=[.!?;]) ", block.text)
        return _pack(sentences, " ", "", count, max_tokens)
    header = "\n".join(block.rows[: block.header_rows])
    if count(header) > max_tokens // 2:
        return _pack(list(block.rows), "\n", "", count, max_tokens)
    return _pack(list(block.rows[block.header_rows :]), "\n", header, count, max_tokens)


def _pack(
    units: list[str], separator: str, header: str, count: CountTokens, max_tokens: int
) -> list[str]:
    """Join units up to the limit, repeating the header. An oversized unit is cut at words."""
    prefix = [header] if header else []
    pieces: list[str] = []
    current: list[str] = []
    for unit in (part for u in units for part in _split_words(u, prefix, count, max_tokens)):
        if current and count(separator.join([*prefix, *current, unit])) > max_tokens:
            pieces.append(separator.join([*prefix, *current]))
            current = []
        current.append(unit)
    return [*pieces, separator.join([*prefix, *current])]


def _split_words(unit: str, prefix: list[str], count: CountTokens, max_tokens: int) -> list[str]:
    if count("\n".join([*prefix, unit])) <= max_tokens:
        return [unit]
    words = unit.split(" ")
    if len(words) == 1:
        return [unit]
    middle = len(words) // 2
    halves = (" ".join(words[:middle]), " ".join(words[middle:]))
    return [part for half in halves for part in _split_words(half, prefix, count, max_tokens)]
