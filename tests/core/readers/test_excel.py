"""Excel analysis and score reading on synthetic files (fake names only)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.core.readers.helpers import one_sheet
from vedomost import synthetic
from vedomost.core.models import StudentStatus
from vedomost.core.readers import ReaderError, ReaderErrorCode, inspect_excel, read_scores
from vedomost.core.readers.excel import (
    ColumnRole,
    ReadIssueCode,
    detect_header_row,
    is_absent_marker,
    normalize,
)

d = Decimal


@pytest.fixture(scope="module")
def journal() -> bytes:
    return synthetic.emaktab_journal_xlsx()


def test_normalize_unifies_apostrophes() -> None:
    assert normalize("  O‘quvchining   ISMI ") == "o'quvchining ismi"
    assert normalize("Oʻquvchi") == normalize("O'quvchi")


@pytest.mark.parametrize("marker", ["kelmadi", "N/B", "н/б", " nb ", "Kelmagan"])
def test_absent_markers(marker: str) -> None:
    assert is_absent_marker(marker)


def test_absent_marker_rejects_other_text() -> None:
    assert not is_absent_marker("yo'q")
    assert not is_absent_marker(d(0))


def test_journal_preview(journal: bytes) -> None:
    preview = inspect_excel(journal)
    first, second = preview.sheets
    assert (first.name, first.header_row, first.data_rows) == ("9-B", 5, 12)
    assert first.name_column == "B"
    assert first.score_columns[:2] == ("G", "I")  # 1-BSB and CHSB before date columns
    roles = {c.letter: c.role for c in first.columns}
    assert roles["A"] is ColumnRole.NUMBER
    assert roles["H"] is ColumnRole.EMPTY  # 2-BSB not held yet
    g = next(c for c in first.columns if c.letter == "G")
    assert (g.title, g.numeric_cells, g.absent_markers, g.empty_cells) == ("1-BSB", 10, 1, 1)
    assert (second.header_row, second.data_rows, second.score_columns) == (1, 8, ("C", "D"))


def test_preview_is_masked(journal: bytes) -> None:
    preview = inspect_excel(journal)
    dumped = preview.model_dump_json()
    for name in synthetic.FAKE_NAMES:
        assert name not in dumped
        assert name.split()[0] not in dumped
    sheet = preview.sheets[0]
    assert len(sheet.sample_rows) == 3
    assert sheet.sample_rows[0][:2] == ("1", "Student_1")
    assert sheet.sample_rows[0][6] == "17"
    assert "Namuna maktabi" not in dumped  # title rows are never included


def test_preview_masks_free_text_cells() -> None:
    data = one_sheet(
        [
            ["№", "F.I.Sh", "Izoh", "BSB"],
            [1, "Sinovov Anvar", "kasal edi", 12],
            [2, "Testov Bekzod", None, "kelmadi"],
        ]
    )
    (sheet,) = inspect_excel(data).sheets
    assert sheet.sample_rows[0] == ("1", "Student_1", "<text>", "12")
    assert sheet.sample_rows[1] == ("2", "Student_2", "", "kelmadi")


def test_read_scores_statuses_and_issues(journal: bytes) -> None:
    sheet = read_scores(journal, "9-B", "B", "G")
    assert len(sheet.students) == 12
    assert sheet.students[0].total == d(17)
    assert sheet.students[7].total == d(23)  # text "23" parsed
    assert sheet.students[3].status is StudentStatus.ABSENT
    assert sheet.students[10].status is StudentStatus.MISSING
    assert sheet.excel_rows[0] == 6
    assert [(i.code, i.excel_row, i.student_index) for i in sheet.issues] == [
        (ReadIssueCode.ABSENT_MARKER, 9, 3),
        (ReadIssueCode.MISSING_SCORE, 16, 10),
    ]


def test_footer_row_is_not_a_student(journal: bytes) -> None:
    sheet = read_scores(journal, "9-B", "B", "I")
    assert all("rtacha" not in s.display_name for s in sheet.students)
    assert len(sheet.students) == 12


def test_summary_has_no_names_or_scores(journal: bytes) -> None:
    summary = read_scores(journal, "9-B", "B", "G").summary()
    assert summary["students"] == 12
    assert summary["by_status"] == {"ok": 10, "absent": 1, "missing": 1}
    text = str(summary)
    assert not any(name.split()[0] in text for name in synthetic.FAKE_NAMES)
    assert "17" not in text


def test_sheet_lookup_ignores_case_and_spaces(journal: bytes) -> None:
    assert read_scores(journal, " 9-v ", "B", "C").sheet == "9-V"


def test_comma_and_dot_scores() -> None:
    data = one_sheet([["F.I.Sh", "Ball"], ["A Ali", "16,8"], ["B Vali", "16.8"], ["C G", 16.8]])
    sheet = read_scores(data, "Sheet", "a", "b")
    assert {s.total for s in sheet.students} == {d("16.8")}


def test_unreadable_score_and_score_without_name() -> None:
    data = one_sheet(
        [
            ["F.I.Sh", "BSB"],
            ["A Ali", "o'n yetti"],
            [None, 12],
            ["B Vali", 10],
        ]
    )
    sheet = read_scores(data, "Sheet", "A", "B")
    assert [s.status for s in sheet.students] == [StudentStatus.MISSING, StudentStatus.OK]
    assert [i.code for i in sheet.issues] == [
        ReadIssueCode.UNREADABLE_SCORE,
        ReadIssueCode.SCORE_WITHOUT_NAME,
    ]
    assert sheet.issues[1].student_index is None


def test_known_per_question_columns() -> None:
    data = one_sheet(
        [
            ["F.I.Sh", "1", "2", "3", "Jami"],
            ["A Ali", 4, None, 3, 17],
            ["B Vali", "2,5", "x", None, "kelmadi"],
        ]
    )
    sheet = read_scores(data, "Sheet", "A", "E", known_columns={"1": "B", "2": "C", "3": "D"})
    first, second = sheet.students
    assert dict(first.known) == {"1": d(4), "3": d(3)}
    assert dict(second.known) == {"1": d("2.5")}
    assert second.status is StudentStatus.ABSENT
    assert [(i.code, i.column) for i in sheet.issues] == [
        (ReadIssueCode.UNREADABLE_KNOWN_VALUE, "C"),
        (ReadIssueCode.ABSENT_MARKER, "E"),
    ]


def test_without_header_guesses_name_column() -> None:
    data = one_sheet([[1, "Sinovov Anvar", 12], [2, "Testov Bekzod", 15], [3, "Misolov S", 9]])
    (sheet,) = inspect_excel(data).sheets
    assert sheet.header_row is None
    assert sheet.name_column == "B"
    assert sheet.score_columns == ("C",)
    assert {c.letter: c.role for c in sheet.columns}["A"] is ColumnRole.NUMBER
    assert "no header row recognised; columns are named by letter" in sheet.warnings
    assert len(read_scores(data, "Sheet", "B", "C").students) == 3


def test_table_ends_after_empty_gap() -> None:
    rows: list[list[str | int | None]] = [["F.I.Sh", "BSB"], ["A Ali", 5], [None], [None], [None]]
    rows.append(["Izoh: boshqa jadval", 1])
    sheet = read_scores(one_sheet(rows), "Sheet", "A", "B")
    assert len(sheet.students) == 1


def test_empty_sheet_preview() -> None:
    (sheet,) = inspect_excel(one_sheet([["F.I.Sh", "BSB"]])).sheets
    assert sheet.data_rows == 0
    assert "no student rows found" in sheet.warnings


def test_detect_header_prefers_keyword_rows() -> None:
    rows = [("Hisobot", "2026"), (None,), ("№", "F.I.Sh", "1-BSB"), ("1", "A", "5")]
    assert detect_header_row(rows) == 2
    assert detect_header_row([("a", "b"), ("c", "d")]) is None


@pytest.mark.parametrize(
    ("sheet", "column", "code"),
    [
        ("Yo'q", "B", ReaderErrorCode.SHEET_NOT_FOUND),
        ("9-B", "Z", ReaderErrorCode.COLUMN_NOT_FOUND),
        ("9-B", "1", ReaderErrorCode.COLUMN_NOT_FOUND),
    ],
)
def test_bad_sheet_or_column(
    journal: bytes, sheet: str, column: str, code: ReaderErrorCode
) -> None:
    with pytest.raises(ReaderError) as info:
        read_scores(journal, sheet, "B", column)
    assert info.value.code is code
