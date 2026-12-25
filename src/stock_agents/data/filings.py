"""10-K, 10-Q and earnings-release documents from SEC EDGAR."""

import json
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol

from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict

from stock_agents.data.common import NEW_YORK, is_valid_ticker
from stock_agents.data.sec import TICKERS_URL, SecClient, find_cik

SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"
FOLDER_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/"
REFRESH_AFTER = timedelta(hours=1)
EARNINGS_ITEM = "2.02"  # 8-K item "Results of Operations and Financial Condition"

Form = Literal["10-K", "10-Q", "8-K"]


class FilingsDataError(RuntimeError):
    """Filings are missing or could not be downloaded."""


class Filing(BaseModel):
    model_config = ConfigDict(frozen=True)

    ticker: str
    company: str
    form: Form
    accession: str  # the SEC's unique number for a filing
    filed_at: date
    period_end: date  # for an 8-K, the day of the announcement
    folder_url: str
    main_document: str


class Document(BaseModel):
    url: str
    html: str


class FilingsProvider(Protocol):
    def list_filings(self, ticker: str, as_of: date, counts: dict[Form, int]) -> list[Filing]:
        """The latest `counts[form]` filings of each form that were public on `as_of`."""
        ...

    def get_documents(self, filing: Filing) -> list[Document]:
        """The report itself, or the press-release exhibits of an 8-K."""
        ...


class SecFilingsProvider:
    def __init__(
        self,
        cache_path: Path,
        predecessor_ciks: dict[str, list[int]],
        get_text: Callable[[str], str] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(NEW_YORK),
    ) -> None:
        self._folder = cache_path / "filings"
        self._predecessor_ciks = predecessor_ciks
        self._get_text = get_text or SecClient(FilingsDataError).get_text
        self._now = now

    def list_filings(self, ticker: str, as_of: date, counts: dict[Form, int]) -> list[Filing]:
        if not is_valid_ticker(ticker):
            raise FilingsDataError(f"not a valid ticker: {ticker!r}")
        cik = find_cik(json.loads(self._get_listing(TICKERS_URL, "tickers.json", as_of)), ticker)
        if cik is None:
            raise FilingsDataError(f"the SEC does not list {ticker}")
        found: dict[Form, list[Filing]] = {form: [] for form in counts}
        for company in [cik, *self._predecessor_ciks.get(ticker, [])]:
            for filing in self._newest_first(ticker, company, as_of):
                same_form = found.get(filing.form)
                # A merged company can file one report under both its old and new number.
                is_new = same_form is not None and all(
                    filing.accession != other.accession for other in same_form
                )
                if is_new and len(same_form) < counts[filing.form]:
                    same_form.append(filing)
                if all(len(found[form]) >= count for form, count in counts.items()):
                    break
        return [filing for filings in found.values() for filing in filings]

    def get_documents(self, filing: Filing) -> list[Document]:
        names = self._press_releases(filing) if filing.form == "8-K" else [filing.main_document]
        return [
            Document(url=filing.folder_url + name, html=self._get_file(filing, name))
            for name in names
        ]

    def _newest_first(self, ticker: str, cik: int, as_of: date) -> Iterator[Filing]:
        """Reads the older pages of the list only if the caller still needs more."""
        first = f"CIK{cik:010d}.json"
        listing = json.loads(self._get_listing(SUBMISSIONS_URL.format(name=first), first, as_of))
        company = listing["name"]
        yield from _to_filings(ticker, company, cik, listing["filings"]["recent"], as_of)
        for page in listing["filings"]["files"]:
            name = page["name"]
            older = json.loads(self._get_listing(SUBMISSIONS_URL.format(name=name), name, as_of))
            yield from _to_filings(ticker, company, cik, older, as_of)

    def _press_releases(self, filing: Filing) -> list[str]:
        """File names of the EX-99 exhibits, which hold the earnings release."""
        index = BeautifulSoup(self._get_file(filing, f"{filing.accession}-index.html"), "lxml")
        names = []
        for row in index.select("table.tableFile tr"):
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
            if len(cells) >= 4 and cells[3].startswith("EX-99"):
                name = cells[2].split()[0]
                if name.endswith((".htm", ".html")):
                    names.append(name)
        return names

    def _get_file(self, filing: Filing, name: str) -> str:
        """Filed documents never change, so they are cached for good."""
        path = self._folder / filing.accession / name
        if not path.exists():
            _write(path, self._get_text(filing.folder_url + name))
        return path.read_text(encoding="utf-8")

    def _get_listing(self, url: str, name: str, as_of: date) -> str:
        """A list covers every day before its download, and its own day for a short while."""
        path = self._folder / "lists" / name
        if path.exists():
            stored = json.loads(path.read_text(encoding="utf-8"))
            downloaded = datetime.fromisoformat(stored["downloaded"])
            covers_day = downloaded.astimezone(NEW_YORK).date() > as_of
            if covers_day or self._now() - downloaded < REFRESH_AFTER:
                return stored["text"]
        now, text = self._now(), self._get_text(url)
        _write(path, json.dumps({"downloaded": now.isoformat(), "text": text}))
        return text


def _to_filings(
    ticker: str, company: str, cik: int, columns: dict, as_of: date
) -> Iterator[Filing]:
    """The SEC sends one list per column. Amended forms such as 10-K/A are left out."""
    names = ("form", "filingDate", "reportDate", "accessionNumber", "primaryDocument", "items")
    for form, filed, period, accession, document, items in zip(
        *(columns[name] for name in names), strict=True
    ):
        if form not in ("10-K", "10-Q", "8-K") or date.fromisoformat(filed) > as_of:
            continue
        if form == "8-K" and EARNINGS_ITEM not in items.split(","):
            continue
        yield Filing(
            ticker=ticker,
            company=company,
            form=form,
            accession=accession,
            filed_at=date.fromisoformat(filed),
            period_end=date.fromisoformat(period or filed),
            folder_url=FOLDER_URL.format(cik=cik, folder=accession.replace("-", "")),
            main_document=document,
        )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".tmp")
    partial.write_text(text, encoding="utf-8")
    partial.replace(path)
