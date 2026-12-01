"""Blank vedomost templates: question columns and optional maxima row."""

from __future__ import annotations

from decimal import Decimal

from vedomost.core.models import AssessmentKind
from vedomost.core.readers.template import structure_from_rows


def test_bsb_columns_without_maxima() -> None:
    rows = [["Sarlavha"], [], ["№", "F.I.Sh", "1", "2", "3", "Jami ball", "%"], ["1", ""]]
    info = structure_from_rows(rows)
    assert info is not None
    assert (info.kind, info.columns, info.maxima) == (AssessmentKind.BSB, ("1", "2", "3"), None)


def test_bsb_maxima_row() -> None:
    rows = [["№", "F.I.Sh", "1", "2", "Jami"], ["", "Maks ball", "4", "2,5", "6,5"]]
    info = structure_from_rows(rows)
    assert info is not None
    assert info.maxima == (Decimal(4), Decimal("2.5"))


def test_chsb_letters_latin_and_cyrillic() -> None:
    latin = structure_from_rows([["№", "Ism", "B", "Q", "M", "Jami ball"]])
    cyrillic = structure_from_rows([["№", "Исм", "Б", "Қ", "М", "Жами"]])
    assert latin is not None
    assert cyrillic is not None
    assert latin.kind is AssessmentKind.CHSB
    assert latin.columns == cyrillic.columns == ("B", "Q", "M")


def test_no_template() -> None:
    assert structure_from_rows([["№", "F.I.Sh", "1-BSB", "CHSB"], ["1", "Ali", "17", "28"]]) is None
    assert structure_from_rows([["1"], ["B", "B"]]) is None  # a single "1" or repeated letters


def test_several_tables_in_one_namuna() -> None:
    from tests.core.readers.helpers import side_by_side_template
    from vedomost.core.readers.template import excel_template, excel_templates

    found = excel_templates(side_by_side_template())
    assert [(t.kind, len(t.columns)) for t in found] == [
        (AssessmentKind.BSB, 10),
        (AssessmentKind.BSB, 5),
        (AssessmentKind.CHSB, 3),
    ]
    first = excel_template(side_by_side_template())
    assert first is not None
    assert len(first.columns) == 10
