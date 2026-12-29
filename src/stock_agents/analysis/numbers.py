"""Find the numbers in a text, to check that an LLM did not invent any."""

import re
from decimal import Decimal

# Skips digits inside a word, such as the 2 in "Q2".
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[Decimal]:
    """Compares values, so 1,628 equals 1628. Rounded or calculated numbers do not match."""
    return {Decimal(number.replace(",", "")) for number in NUMBER.findall(text)}
