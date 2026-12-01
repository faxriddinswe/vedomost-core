"""Excel reader for teacher exports (e-maktab journal and hand-made class lists).

Two entry points:

* ``inspect_excel`` -> ``WorkbookPreview``: sheet names, detected header row,
  column titles and roles, and at most 3 **masked** sample rows. This is the
  only thing the agent/LLM ever sees of a file.
* ``read_scores`` -> ``ScoreSheet``: every student row for the code path.
  Never sent to the LLM in full; ``ScoreSheet.summary()`` is the safe part.

ASSUMPTION (ADR-014): the real e-maktab export has not been seen yet. The
detection here is layout-agnostic (header found by keywords, columns by content)
and is tested on synthetic files that mimic a typical journal export. Adjust
when the real sample arrives.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TypeGuard

from openpyxl.utils import column_index_from_string, get_column_letter
from pydantic import BaseModel, ConfigDict

from vedomost.core.models import Student, StudentStatus
from vedomost.core.numbers import format_number, parse_score
from vedomost.core.readers.errors import ReaderError, ReaderErrorCode
from vedomost.core.readers.workbook import CellValue, SheetGrid, load_grids

SAMPLE_ROWS = 3
HEADER_SEARCH_ROWS = 30
#: This many consecutive empty rows end the student table.
EMPTY_ROWS_END_TABLE = 3

_FROZEN = ConfigDict(frozen=True, extra="forbid")


def normalize(text: str) -> str:
    """Lowercase, unify apostrophes (ʻ ʼ ‘ ’ ` → '), collapse spaces."""
    text = re.sub(r"[ʻʼ‘’`´]", "'", text.lower())
    return " ".join(text.split())


_NUMBER_HEADER = re.compile(r"^(№|#|n|nr|no\.?|t/r|t\.r\.?|т/р|n/n|п/п)$")
_NAME_HEADER = re.compile(
    r"(ism|familiya|f\.?\s?i\.?\s?sh|f\.?\s?i\.?\s?o|o'quvchi|fio|ф\.?\s?и\.?\s?о|"
    r"фамилия|имя|ученик|ўқувчи|исм)"
)
_SCORE_HEADER = re.compile(
    r"(bsb|chsb|бсб|чсб|ball|балл|jami|итог|baho|оценка|natija|chorak|summativ)"
)
_FOOTER = re.compile(
    r"^(o'rtacha|ўртача|средн|jami|итого|всего|imzo|o'qituvchi|sinf rahbari|direktor|"
    r"mb rahbari|o'tibdo')"
)
#: Cell texts meaning "the student did not take part". Anything else non-numeric
#: is reported as unreadable and the teacher is asked (never guessed).
ABSENT_MARKERS = frozenset(
    {"kelmadi", "kelmagan", "qatnashmadi", "n/b", "nb", "n.b.", "н/б", "нб", "н.б.", "abs"}
)


class ColumnRole(StrEnum):
    """What a column most likely holds."""

    NUMBER = "number"  # row number (№)
    NAME = "name"  # student names
    SCORE = "score"  # numbers / absence markers
    ID = "id"  # long identifiers (e.g. e-maktab student IDs); never shown
    TEXT = "text"
    EMPTY = "empty"


class ColumnInfo(BaseModel):
    """One column as the agent sees it (no student data)."""

    model_config = _FROZEN

    letter: str
    title: str
    role: ColumnRole
    numeric_cells: int
    absent_markers: int
    empty_cells: int
    #: Assessment found in the header block, e.g. "1-BSB" / "CHSB" (None for other columns).
    assessment: str | None = None
    assessment_date: str | None = None  # "23.10" when the header shows the date
    max_points: Decimal | None = None  # maximum shown under the label (e.g. 30)


class SheetPreview(BaseModel):
    """Masked preview of one sheet: safe to send to the LLM."""

    model_config = _FROZEN

    name: str
    visible: bool
    header_row: int | None  # Excel row number (1-based)
    data_rows: int
    columns: tuple[ColumnInfo, ...]
    sample_rows: tuple[tuple[str, ...], ...]
    name_column: str | None
    score_columns: tuple[str, ...]  # likely score columns, keyword titles (BSB, CHSB) first
    warnings: tuple[str, ...]
    class_hint: str | None = None  # "7-A" from a title row such as "Sinf: 7-A ..."
    subject_hint: str | None = None  # "Fizika" from a title row such as "Fan: Fizika"
    #: Teacher named in a title row ("o'qituvchining FIO: …"). Used only to check the file
    #: belongs to the sender (ADR-044); never sent to the LLM or stored.
    teacher_hint: str | None = None


class WorkbookPreview(BaseModel):
    """All sheets of one uploaded workbook."""

    model_config = _FROZEN

    sheets: tuple[SheetPreview, ...]


class ReadIssueCode(StrEnum):
    """Row-level findings while reading scores."""

    MISSING_SCORE = "missing_score"  # empty cell → ask the teacher
    UNREADABLE_SCORE = "unreadable_score"  # text that is neither a number nor a marker
    ABSENT_MARKER = "absent_marker"  # "kelmadi" / "n/b" → status ABSENT (confirm)
    SCORE_WITHOUT_NAME = "score_without_name"  # number in a row with no name
    UNREADABLE_KNOWN_VALUE = "unreadable_known_value"  # per-question cell not a number


class ReadIssue(BaseModel):
    """Finding for one row. Holds positions only: no names, no values."""

    model_config = _FROZEN

    code: ReadIssueCode
    excel_row: int
    student_index: int | None  # 0-based index into ScoreSheet.students
    column: str


class ScoreSheet(BaseModel):
    """All students of one sheet, in file order. Never sent to the LLM in full."""

    model_config = _FROZEN

    sheet: str
    name_column: str
    score_column: str
    students: tuple[Student, ...]
    excel_rows: tuple[int, ...]
    issues: tuple[ReadIssue, ...]

    def summary(self) -> dict[str, object]:
        """Counts and issue positions only (safe for logs and the LLM)."""
        status_counts = {status.value: 0 for status in StudentStatus}
        for student in self.students:
            status_counts[student.status.value] += 1
        return {
            "sheet": self.sheet,
            "students": len(self.students),
            "by_status": status_counts,
            "issues": [
                {"code": i.code.value, "row": i.excel_row, "student": i.student_index}
                for i in self.issues
            ],
        }


# --------------------------------------------------------------------- analysis


def _is_number(cell: CellValue) -> bool:
    if isinstance(cell, Decimal):
        return True
    if isinstance(cell, str):
        try:
            parse_score(cell)
        except ValueError:
            return False
        return True
    return False


def is_absent_marker(cell: CellValue) -> bool:
    """True for "kelmadi", "n/b" and similar."""
    return isinstance(cell, str) and normalize(cell) in ABSENT_MARKERS


def _is_text(cell: CellValue) -> TypeGuard[str]:
    return isinstance(cell, str) and not _is_number(cell) and not is_absent_marker(cell)


def _header_score(row: Sequence[CellValue]) -> int:
    texts = [normalize(cell) for cell in row if _is_text(cell)]
    if len(texts) < 2:
        return 0
    hits = sum(
        1
        for text in texts
        if _NUMBER_HEADER.match(text) or _NAME_HEADER.search(text) or _SCORE_HEADER.search(text)
    )
    return hits * 10 + len(texts) if hits else 0


def detect_header_row(rows: Sequence[Sequence[CellValue]]) -> int | None:
    """0-based index of the header row, or None if no keyword header exists."""
    best, best_score = None, 0
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        score = _header_score(row)
        if score > best_score:
            best, best_score = index, score
    return best


def _cell(row: Sequence[CellValue], index: int) -> CellValue:
    return row[index] if index < len(row) else None


def _table_rows(
    rows: Sequence[Sequence[CellValue]], start: int, name_index: int | None
) -> list[int]:
    """0-based indices of table rows after ``start`` until a footer or a gap."""
    result: list[int] = []
    empty_run = 0
    for index in range(start, len(rows)):
        row = rows[index]
        if all(cell is None for cell in row):
            empty_run += 1
            if empty_run >= EMPTY_ROWS_END_TABLE and result:
                break
            continue
        empty_run = 0
        first_text = next((normalize(c) for c in row if isinstance(c, str) and _is_text(c)), "")
        name = _cell(row, name_index) if name_index is not None else None
        probe = normalize(name) if isinstance(name, str) else first_text
        if _FOOTER.match(probe):
            break
        result.append(index)
    return result


def _title(value: CellValue) -> str:
    """Header text; numeric headers ("1.0") shown as plain numbers ("1")."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format_number(value, ".", places=4)
    return str(value)


def _is_sequence_column(values: Sequence[CellValue]) -> bool:
    numbers = [v for v in values if isinstance(v, Decimal)]
    return len(numbers) >= 2 and numbers == [Decimal(i) for i in range(1, len(numbers) + 1)]


_LONG_ID = re.compile(r"^\d{9,}$")
_KIND = re.compile(r"(?<![a-z])(chsb|чсб|bsb|бсб)(?![a-z])", re.IGNORECASE)
# Cells are whitespace-normalised and capped by the workbook loader, and every gap below is
# bounded anyway: adjacent unbounded `\s*` would backtrack quadratically on a long space run.
_KIND_NUMBER = re.compile(r"(\d)\s{0,6}[-–]?\s{0,6}(?:bsb|бсб)", re.IGNORECASE)
_DATE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})(?![\d])")
_MAX_IN_TEXT = re.compile(r"(\d{1,3}(?:[.,]\d)?)\s{0,6}ball", re.IGNORECASE)
_CLASS_HINT = re.compile(
    r"sinf\w{0,12}\s{0,6}:?\s{0,6}(\d{1,2})\s{0,6}[-\s]?\s{0,6}[\"'«]?"
    r"([A-Za-zА-Яа-яЎўҚқҒғҲҳ])(?![A-Za-zА-Яа-я])",
    re.IGNORECASE,
)
_SUBJECT_HINT = re.compile(r"^\s*fan\s*:\s*(.{2,40}?)\s*$", re.IGNORECASE)
_TEACHER_HINT = re.compile(
    r"^\s*(?:fan\s+)?(?:o['‘’ʻʼ`]?|[ўу]|ў)[qқ]ituvchi\w*(?:\s+(?:fio|ф\.?и\.?о\.?|f\.?i\.?o\.?))?"
    r"\s*:\s*(.{3,120}?)\s*$",
    re.IGNORECASE,
)
_CYRILLIC_CLASS = {"А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Е": "E", "Ж": "J"}


def _is_long_id(cell: CellValue) -> bool:
    """13-digit student IDs, 19-digit lesson IDs and similar identifiers."""
    if isinstance(cell, Decimal):
        return cell == cell.to_integral_value() and len(str(abs(int(cell)))) >= 9
    return isinstance(cell, str) and bool(_LONG_ID.match(cell.strip()))


def _student_start(rows: Sequence[Sequence[CellValue]], header: int) -> int:
    """First student row: where a row-number column starts 1, 2, … (multi-row headers)."""
    for r in range(header + 1, min(len(rows) - 1, header + 15)):
        for c in range(min(3, len(rows[r]))):
            if _cell(rows[r], c) == Decimal(1) and _cell(rows[r + 1], c) == Decimal(2):
                return r
    return header + 1


def _block_title(rows: Sequence[Sequence[CellValue]], header: int, start: int, i: int) -> str:
    """Join the header block cells of one column ("23.10 BSB 30"); identifiers skipped."""
    parts: list[str] = []
    for r in range(header, start):
        value = _cell(rows[r], i)
        if value is None or _is_long_id(value):
            continue
        text = _title(value)
        if text and text not in parts:
            parts.append(text)
    return " ".join(parts)


def _assessment_info(
    cells: Sequence[CellValue],
) -> tuple[str | None, int | None, str | None, Decimal | None]:
    """(kind, explicit number, date, maximum) from a column's header block cells."""
    kind: str | None = None
    number: int | None = None
    date: str | None = None
    maximum: Decimal | None = None
    for cell in cells:
        if cell is None or _is_long_id(cell):
            continue
        if isinstance(cell, Decimal):
            if kind is not None and maximum is None and 0 < cell <= 100:
                maximum = cell
            continue
        text = str(cell)
        found = _KIND.search(text)
        if found and kind is None:
            kind = "CHSB" if found.group(1).lower() in ("chsb", "чсб") else "BSB"
            explicit = _KIND_NUMBER.search(text)
            number = int(explicit.group(1)) if explicit else None
            in_text = _MAX_IN_TEXT.search(text)
            if in_text:
                maximum = parse_score(in_text.group(1))
        date_match = _DATE.search(text)
        if date_match and date is None and 1 <= int(date_match.group(2)) <= 12:
            date = f"{int(date_match.group(1)):02d}.{int(date_match.group(2)):02d}"
    return kind, number, date, maximum


def _hints(
    rows: Sequence[Sequence[CellValue]], header: int | None
) -> tuple[str | None, str | None, str | None]:
    """Class, subject and teacher from title rows ("Sinf: 7-A …", "Fan: Fizika",
    "o'qituvchining FIO: …"); nothing else is read."""
    class_hint = subject_hint = teacher_hint = None
    for row in rows[: header if header is not None else 10]:
        for cell in row:
            if not isinstance(cell, str):
                continue
            if class_hint is None and (found := _CLASS_HINT.search(cell)):
                letter = found.group(2).upper()
                class_hint = f"{found.group(1)}-{_CYRILLIC_CLASS.get(letter, letter)}"
            if subject_hint is None and (found := _SUBJECT_HINT.match(cell)):
                subject_hint = found.group(1).strip()
            if teacher_hint is None and (found := _TEACHER_HINT.match(cell)):
                teacher_hint = found.group(1).strip()
    return class_hint, subject_hint, teacher_hint


@dataclass
class _Analysis:
    header: int | None
    start: int
    titles: list[str]
    table: list[int]
    name_index: int | None
    columns: list[ColumnInfo]
    warnings: list[str]
    class_hint: str | None
    subject_hint: str | None
    teacher_hint: str | None


def _analyze(grid: SheetGrid) -> _Analysis:
    rows = grid.rows
    width = max((len(row) for row in rows), default=0)
    header = detect_header_row(rows)
    warnings: list[str] = []
    if header is None:
        warnings.append("no header row recognised; columns are named by letter")
    start = _student_start(rows, header) if header is not None else 0
    titles = [
        _block_title(rows, header, start, i) if header is not None else "" for i in range(width)
    ]
    class_hint, subject_hint, teacher_hint = _hints(rows, header)

    candidate = _table_rows(rows, start, None)
    column_values = [[_cell(rows[r], i) for r in candidate] for i in range(width)]

    name_index = next(
        (i for i, title in enumerate(titles) if _NAME_HEADER.search(normalize(title))), None
    )
    if name_index is None:
        text_counts = [sum(_is_text(v) for v in values) for values in column_values]
        if text_counts and max(text_counts) > 0:
            name_index = text_counts.index(max(text_counts))
            warnings.append("name column guessed from content")
    table = _table_rows(rows, start, name_index)
    if name_index is not None:
        table = [r for r in table if _is_text(_cell(rows[r], name_index))]

    columns = []
    bsb_seen = 0
    for i in range(width):
        values = [_cell(rows[r], i) for r in table]
        numeric = sum(_is_number(v) for v in values)
        absent = sum(is_absent_marker(v) for v in values)
        empty = sum(v is None for v in values)
        ids = sum(_is_long_id(v) for v in values)
        title = normalize(titles[i])
        block = [_cell(rows[r], i) for r in range(header, start)] if header is not None else []
        kind, number, date, maximum = _assessment_info(block)
        if i == name_index:
            role = ColumnRole.NAME
        elif ids and ids * 2 >= len(values) - empty:
            role = ColumnRole.ID
        elif _NUMBER_HEADER.match(title) or (
            _is_sequence_column(values) and (not title or i < (name_index or 0))
        ):
            role = ColumnRole.NUMBER
        elif numeric and (kind is not None or (numeric + absent) * 2 >= len(values)):
            role = ColumnRole.SCORE
        elif empty == len(values):
            role = ColumnRole.EMPTY
        else:
            role = ColumnRole.TEXT
        assessment = None
        if kind == "CHSB":
            assessment = "CHSB"
        elif kind == "BSB":
            bsb_seen += 1
            assessment = f"{number or bsb_seen}-BSB"
        columns.append(
            ColumnInfo(
                letter=get_column_letter(i + 1),
                title=titles[i],
                role=role,
                numeric_cells=numeric,
                absent_markers=absent,
                empty_cells=empty,
                assessment=assessment,
                assessment_date=date,
                max_points=maximum,
            )
        )
    if not table:
        warnings.append("no student rows found")
    return _Analysis(
        header,
        start,
        titles,
        table,
        name_index,
        columns,
        warnings,
        class_hint,
        subject_hint,
        teacher_hint,
    )


def _mask(value: CellValue, *, is_name: bool, row_number: int) -> str:
    if value is None:
        return ""
    if is_name:
        return f"Student_{row_number}"
    if _is_long_id(value):
        return "<id>"
    if isinstance(value, Decimal):
        return format_number(value, ".", places=4)
    if _is_number(value) or is_absent_marker(value):
        return value
    return "<text>"


def preview_sheet(grid: SheetGrid) -> SheetPreview:
    """Masked preview of one sheet."""
    analysis = _analyze(grid)
    samples = []
    for number, r in enumerate(analysis.table[:SAMPLE_ROWS], start=1):
        row = grid.rows[r]
        samples.append(
            tuple(
                _mask(_cell(row, i), is_name=i == analysis.name_index, row_number=number)
                for i in range(len(analysis.columns))
            )
        )
    return SheetPreview(
        name=grid.name,
        visible=grid.visible,
        header_row=analysis.header + 1 if analysis.header is not None else None,
        data_rows=len(analysis.table),
        columns=tuple(analysis.columns),
        sample_rows=tuple(samples),
        name_column=(
            get_column_letter(analysis.name_index + 1) if analysis.name_index is not None else None
        ),
        score_columns=tuple(
            c.letter
            for c in sorted(
                (c for c in analysis.columns if c.role is ColumnRole.SCORE),
                key=lambda c: (
                    c.assessment is None,
                    not _SCORE_HEADER.search(normalize(c.title)),
                ),
            )
        ),
        warnings=tuple(analysis.warnings),
        class_hint=analysis.class_hint,
        subject_hint=analysis.subject_hint,
        teacher_hint=analysis.teacher_hint,
    )


def inspect_excel(data: bytes) -> WorkbookPreview:
    """Masked overview of every sheet (for the agent)."""
    return WorkbookPreview(sheets=tuple(preview_sheet(grid) for grid in load_grids(data)))


# ----------------------------------------------------------------------- scores


def _column(letter: str, width: int) -> int:
    try:
        index = column_index_from_string(letter.strip().upper()) - 1
    except ValueError as error:
        raise ReaderError(ReaderErrorCode.COLUMN_NOT_FOUND, f"bad column {letter!r}") from error
    if index >= width:
        raise ReaderError(ReaderErrorCode.COLUMN_NOT_FOUND, f"column {letter} is empty")
    return index


def _find_sheet(grids: Sequence[SheetGrid], sheet: str) -> SheetGrid:
    for grid in grids:
        if grid.name == sheet:
            return grid
    for grid in grids:
        if normalize(grid.name) == normalize(sheet):
            return grid
    raise ReaderError(ReaderErrorCode.SHEET_NOT_FOUND, "no sheet with that name")


def read_scores(
    data: bytes,
    sheet: str,
    name_column: str,
    score_column: str,
    *,
    known_columns: Mapping[str, str] | None = None,
) -> ScoreSheet:
    """Read every student of ``sheet``.

    ``known_columns`` maps task id → column letter for files that already hold
    real per-question scores; those become ``Student.known`` values.
    Empty score → MISSING, "kelmadi"/"n/b" → ABSENT; both are reported as issues
    so the agent asks the teacher. Nothing is invented.
    """
    grid = _find_sheet(load_grids(data), sheet)
    width = max((len(row) for row in grid.rows), default=0)
    name_index = _column(name_column, width)
    score_index = _column(score_column, width)
    known_indices = {task: _column(letter, width) for task, letter in (known_columns or {}).items()}
    analysis = _analyze(grid)
    start = analysis.start

    students: list[Student] = []
    excel_rows: list[int] = []
    issues: list[ReadIssue] = []
    for r in _table_rows(grid.rows, start, name_index):
        row = grid.rows[r]
        name = _cell(row, name_index)
        score = _cell(row, score_index)
        if not _is_text(name):
            if _is_number(score):
                issues.append(
                    ReadIssue(
                        code=ReadIssueCode.SCORE_WITHOUT_NAME,
                        excel_row=r + 1,
                        student_index=None,
                        column=score_column.upper(),
                    )
                )
            continue
        index = len(students)

        def issue(
            code: ReadIssueCode, column: str, *, row_number: int = r + 1, student: int = index
        ) -> None:
            issues.append(
                ReadIssue(code=code, excel_row=row_number, student_index=student, column=column)
            )

        known: dict[str, Decimal] = {}
        for task, column_index in known_indices.items():
            value = _cell(row, column_index)
            if value is None:
                continue
            try:
                known[task] = parse_score(value)
            except ValueError:
                issue(ReadIssueCode.UNREADABLE_KNOWN_VALUE, get_column_letter(column_index + 1))

        display_name = str(name)
        if isinstance(score, str | Decimal) and _is_number(score):
            student = Student(display_name=display_name, total=parse_score(score), known=known)
        elif is_absent_marker(score):
            issue(ReadIssueCode.ABSENT_MARKER, score_column.upper())
            student = Student(display_name=display_name, status=StudentStatus.ABSENT, known=known)
        else:
            code = ReadIssueCode.MISSING_SCORE if score is None else ReadIssueCode.UNREADABLE_SCORE
            issue(code, score_column.upper())
            student = Student(display_name=display_name, status=StudentStatus.MISSING, known=known)
        students.append(student)
        excel_rows.append(r + 1)

    return ScoreSheet(
        sheet=grid.name,
        name_column=name_column.upper(),
        score_column=score_column.upper(),
        students=tuple(students),
        excel_rows=tuple(excel_rows),
        issues=tuple(issues),
    )
