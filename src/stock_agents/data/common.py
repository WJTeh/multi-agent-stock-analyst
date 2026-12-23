"""Small helpers shared by the data providers."""

import re
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
_TICKER = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")


def is_valid_ticker(ticker: str) -> bool:
    """Checked before a ticker is used in a file name or a request."""
    return _TICKER.fullmatch(ticker) is not None
