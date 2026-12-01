"""Parsing and formatting of scores. Comma and dot are both accepted as decimal separators."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated

from pydantic import BeforeValidator

_SPACES = re.compile(r"[\s  ]+")
_NUMBER = re.compile(r"^[+-]?(\d+([.,]\d*)?|[.,]\d+)$")
#: Longest accepted score text; a score is a short number, anything longer is not one.
MAX_SCORE_CHARS = 64
#: Largest accepted order of magnitude (10**40). Real ids and scores are far smaller; this
#: only stops `Decimal("1E+999999999")` and 1e300 floats from reaching integer arithmetic.
MAX_SCORE_EXPONENT = 40


def parse_score(raw: str | int | float | Decimal) -> Decimal:
    """Parse a score written as "16,8", "16.8", " 17 ", 17, 16.8 or Decimal("16.8").

    Floats (as produced by spreadsheet readers) are converted through their shortest
    repr, so 16.8 becomes Decimal("16.8"), not its binary approximation.
    Raises ``ValueError`` for anything that is not a single plain number.
    """
    if isinstance(raw, bool):
        raise ValueError("a boolean is not a score")
    if isinstance(raw, Decimal):
        value = raw
    elif isinstance(raw, int):
        value = Decimal(raw)
    elif isinstance(raw, float):
        value = Decimal(repr(raw))
    else:
        if len(raw) > MAX_SCORE_CHARS * 4:  # stray spaces are allowed, runaway text is not
            raise ValueError("not a number: text is too long")
        text = _SPACES.sub("", raw)
        if len(text) > MAX_SCORE_CHARS:
            raise ValueError("not a number: text is too long")
        if not _NUMBER.match(text):
            raise ValueError(f"not a number: {raw!r}")
        try:
            value = Decimal(text.replace(",", "."))
        except InvalidOperation as error:  # pragma: no cover - regex already guards this
            raise ValueError(f"not a number: {raw!r}") from error
    if not value.is_finite():
        raise ValueError(f"not a finite number: {raw!r}")
    if value.adjusted() > MAX_SCORE_EXPONENT:
        raise ValueError("number is too large")
    return value


def format_number(value: Decimal, decimal_separator: str = ",", places: int = 1) -> str:
    """Format with at most ``places`` decimals and no trailing zeros: 2.4 -> "2,4", 3.0 -> "3"."""
    quantum = Decimal(1).scaleb(-places)
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    text = f"{rounded:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return text.replace(".", decimal_separator)


def _parse_optional(raw: object) -> object:
    if raw is None:
        return raw
    if isinstance(raw, str | int | float | Decimal):
        return parse_score(raw)
    return raw


#: Decimal field that also accepts "16,8" / "16.8" / 16.8 on input.
Score = Annotated[Decimal, BeforeValidator(_parse_optional)]
