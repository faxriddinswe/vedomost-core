"""The real e-maktab "Fan jurnali" layout (2026-11-17), rebuilt with fake names."""

from __future__ import annotations

from decimal import Decimal

from tests.core.readers.helpers import emaktab_journal, one_sheet
from vedomost.core.models import StudentStatus
from vedomost.core.readers import inspect_excel, read_scores
from vedomost.core.readers.excel import ColumnRole


def _sheet(data: bytes | None = None):  # type: ignore[no-untyped-def]
    return inspect_excel(data or emaktab_journal()).sheets[0]


def test_multi_row_header_and_students() -> None:
    sheet = _sheet()
    assert sheet.header_row == 7
    assert sheet.data_rows == 4
    assert sheet.name_column == "B"


def test_assessment_columns_with_dates_and_maxima() -> None:
    columns = {c.letter: c for c in _sheet().columns}
    found = {
        letter: (c.assessment, c.assessment_date, c.max_points)
        for letter, c in columns.items()
        if c.assessment
    }
    assert found == {
        "G": ("1-BSB", "23.10", Decimal(30)),
        "H": ("2-BSB", "26.10", Decimal(20)),
        "I": ("CHSB", "30.10", Decimal(40)),
    }
    assert _sheet().score_columns[:3] == ("G", "H", "I")


def test_student_ids_are_a_hidden_column() -> None:
    sheet = _sheet()
    assert {c.letter: c.role for c in sheet.columns}["C"] is ColumnRole.ID
    assert all(row[2] == "<id>" for row in sheet.sample_rows)
    assert all("1000000" not in cell for row in sheet.sample_rows for cell in row)


def test_lesson_ids_are_not_part_of_titles() -> None:
    titles = [c.title for c in _sheet().columns]
    assert not any("9000000000000000013" in t for t in titles)  # pragma: allowlist secret


def test_class_and_subject_hints() -> None:
    sheet = _sheet()
    assert (sheet.class_hint, sheet.subject_hint) == ("7-A", "Fizika")
    cyrillic = _sheet(emaktab_journal(class_cell="Sinf: 9-Б 2026/2027 o‘quv yili"))
    assert cyrillic.class_hint == "9-B"


def test_read_scores_of_an_assessment_column() -> None:
    result = read_scores(emaktab_journal(), "Fan jurnali", "B", "G")
    totals = [s.total for s in result.students]
    assert totals == [Decimal(20), Decimal(18), None, Decimal(22)]
    assert result.students[2].status is StudentStatus.MISSING


def test_single_header_row_with_explicit_numbers() -> None:
    data = one_sheet(
        [
            ["№", "O'quvchining ismi", "2-BSB (25 ball)", "CHSB"],
            [1, "Aliyev Vali", 20, 30],
            [2, "Karimova Lola", 18, 28],
        ]
    )
    columns = {c.letter: c for c in _sheet(data).columns}
    assert (columns["C"].assessment, columns["C"].max_points) == ("2-BSB", Decimal(25))
    assert (columns["D"].assessment, columns["D"].max_points) == ("CHSB", None)
