"""Comma and dot must both work for every score."""

from decimal import Decimal

import pytest

from vedomost.core.numbers import format_number, parse_score


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("16,8", "16.8"),
        ("16.8", "16.8"),
        (" 17 ", "17"),
        ("1 7,5", "17.5"),
        (",5", "0.5"),
        ("12.", "12"),
        (17, "17"),
        (16.8, "16.8"),
        (Decimal("2.40"), "2.40"),
        ("-1", "-1"),
    ],
)
def test_parse_score_accepts_comma_and_dot(raw: str | int | float | Decimal, expected: str) -> None:
    assert parse_score(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "abc", "1,2,3", "1.2.3", "1,2.3", "12a", "nan", True])
def test_parse_score_rejects_garbage(raw: str | bool) -> None:
    with pytest.raises(ValueError, match="not"):
        parse_score(raw)


def test_parse_score_rejects_infinity() -> None:
    with pytest.raises(ValueError, match="finite"):
        parse_score(float("inf"))


@pytest.mark.parametrize(
    ("value", "separator", "expected"),
    [
        ("2.4", ",", "2,4"),
        ("2.4", ".", "2.4"),
        ("3.0", ",", "3"),
        ("10", ",", "10"),
        ("63.25", ",", "63,3"),
        ("0", ",", "0"),
        ("-0.04", ",", "0"),
    ],
)
def test_format_number(value: str, separator: str, expected: str) -> None:
    assert format_number(Decimal(value), separator) == expected
