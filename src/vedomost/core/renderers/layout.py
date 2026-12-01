"""Format-independent vedomost layout shared by the xlsx, docx and pdf renderers.

The layout is built only from validated allocations: if validation fails, no layout
(and therefore no file) is produced.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from vedomost.core.models import (
    MAX_STUDENTS,
    Allocation,
    Assessment,
    AssessmentKind,
    Student,
    StudentStatus,
)
from vedomost.core.numbers import format_number
from vedomost.core.validation import ValidationReport, validate_sheet

# Uzbek document wording (part of the school template, not bot UI text).
LABEL_NUMBER = "№"
LABEL_NAME = "O'quvchining ismi familiyasi"
LABEL_TOTAL = "Jami ball"
LABEL_PERCENT = "%"
LABEL_AVERAGE = "O'rtacha ball"
LABEL_ABSENT = "kelmadi"
LABEL_SIGNATURE = "(imzo)"
ROLE_TEACHER = "Fan o'qituvchisi"
ROLE_DEPUTY = "MB RAHBARI"
ROLE_REVIEWER = "O'TIBDO'"

#: Above this total width (in Excel character units) the page turns to landscape.
LANDSCAPE_THRESHOLD = 100

_FROZEN = ConfigDict(frozen=True, extra="forbid")

#: Longest header/footer text; a title is one line of a document, not a paragraph.
MAX_HEADER_CHARS = 300


class SheetHeader(BaseModel):
    """Title and footer data supplied by the teacher (or their saved profile)."""

    model_config = _FROZEN

    subject: str = Field(max_length=MAX_HEADER_CHARS)
    grade: str = Field(max_length=MAX_HEADER_CHARS)
    assessment_name: str = Field(max_length=MAX_HEADER_CHARS)
    letter: str = Field(default="", max_length=MAX_HEADER_CHARS)
    school: str = Field(default="", max_length=MAX_HEADER_CHARS)
    teacher: str = Field(default="", max_length=MAX_HEADER_CHARS)
    deputy: str = Field(default="", max_length=MAX_HEADER_CHARS)
    reviewer: str = Field(default="", max_length=MAX_HEADER_CHARS)

    @property
    def title(self) -> str:
        """`<school> <subject> fanidan <grade> "<letter>" sinfning <assessment> natijalari`."""
        class_part = f'{self.grade} "{self.letter}"' if self.letter else self.grade
        parts = [
            self.school,
            f"{self.subject} fanidan" if self.subject.strip() else "",
            f"{class_part} sinfning" if class_part.strip() else "",
            f"{self.assessment_name} natijalari",
        ]
        return " ".join(part.strip() for part in parts if part.strip())


class Cell(BaseModel):
    """One table cell. ``value`` is set for numbers so spreadsheets keep them numeric."""

    model_config = _FROZEN

    text: str
    value: Decimal | None = None
    span: int = 1
    align: Literal["left", "center"] = "center"
    bold: bool = False


class Column(BaseModel):
    """Table column: header text and width in Excel character units."""

    model_config = _FROZEN

    title: str
    width: int


class Signature(BaseModel):
    """Footer signature line."""

    model_config = _FROZEN

    role: str
    name: str

    @property
    def text(self) -> str:
        """`Role: (imzo) ____________ Name`."""
        return f"{self.role}: {LABEL_SIGNATURE} ____________ {self.name}".rstrip()


class SheetLayout(BaseModel):
    """Everything a renderer needs; renderers add styling only."""

    model_config = _FROZEN

    title: str
    columns: tuple[Column, ...]
    body: tuple[tuple[Cell, ...], ...]
    summary: tuple[Cell, ...]
    signatures: tuple[Signature, ...]
    file_stem: str
    sheet_name: str = "Vedomost"  # worksheet name when several vedomosts share one file

    @property
    def landscape(self) -> bool:
        """Wide tables (many questions) are printed in landscape."""
        return sum(column.width for column in self.columns) > LANDSCAPE_THRESHOLD


class LayoutError(ValueError):
    """Raised when a layout cannot be built safely; carries the validation report."""

    def __init__(self, message: str, report: ValidationReport | None = None) -> None:
        super().__init__(message)
        self.report = report


SheetEntry = Allocation | Student


def _value_keys(assessment: Assessment) -> list[tuple[str, str]]:
    """(column title, key) pairs for the score columns."""
    if assessment.kind is AssessmentKind.CHSB:
        return [(category, category) for category in assessment.categories]
    return [(task.id, task.id) for task in assessment.tasks]


def _entry_values(assessment: Assessment, allocation: Allocation) -> list[Decimal]:
    if assessment.kind is AssessmentKind.CHSB:
        return [allocation.category_totals[c] for c in assessment.categories]
    return [allocation.values[task.id] for task in assessment.tasks]


def _percent(shown_total: Decimal, total_max: Decimal) -> Decimal:
    # UNCONFIRMED: % is based on the rounded "Jami ball" (open question #2 follow-up).
    return (shown_total * 100 / total_max).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _number_cell(value: Decimal, separator: str) -> Cell:
    return Cell(text=format_number(value, separator), value=value)


def file_stem(header: SheetHeader) -> str:
    raw = f"vedomost_{header.grade}{header.letter}_{header.subject}_{header.assessment_name}"
    cleaned = re.sub(r"[ʻʼ‘’'`\"]", "", raw)
    cleaned = re.sub(r"[^\w-]+", "_", cleaned, flags=re.ASCII)
    return re.sub(r"_+", "_", cleaned).strip("_-") or "vedomost"


def build_layout(
    assessment: Assessment,
    header: SheetHeader,
    entries: Sequence[SheetEntry],
    decimal_separator: str = ",",
) -> SheetLayout:
    """Build the sheet. ``entries`` keep the teacher's row order.

    Each entry is an ``Allocation`` (student with a score) or an absent ``Student``.
    Raises ``LayoutError`` for unresolved missing scores or failed validation.
    """
    if len(entries) > MAX_STUDENTS:
        raise LayoutError(f"more than {MAX_STUDENTS} rows in one vedomost")
    allocations = [entry for entry in entries if isinstance(entry, Allocation)]
    report = validate_sheet(assessment, allocations)
    if not report.ok:
        raise LayoutError("allocations failed validation; refusing to build the sheet", report)
    for entry in entries:
        if isinstance(entry, Student) and entry.status is not StudentStatus.ABSENT:
            raise LayoutError("a student without a score must be marked absent or given a total")

    keys = _value_keys(assessment)
    value_width = 9 if assessment.kind is AssessmentKind.CHSB else 6
    columns = (
        Column(title=LABEL_NUMBER, width=5),
        Column(title=LABEL_NAME, width=34),
        *(Column(title=title, width=value_width) for title, _ in keys),
        Column(title=LABEL_TOTAL, width=10),
        Column(title=LABEL_PERCENT, width=8),
    )

    body: list[tuple[Cell, ...]] = []
    sums = [Decimal(0)] * (len(keys) + 2)
    for index, entry in enumerate(entries, start=1):
        number = Cell(text=str(index), value=Decimal(index))
        if isinstance(entry, Student):
            name = Cell(text=entry.display_name, align="left")
            body.append((number, name, Cell(text=LABEL_ABSENT, span=len(keys) + 2)))
            continue
        name = Cell(text=entry.student.display_name, align="left")
        numbers = [
            *_entry_values(assessment, entry),
            entry.shown_total,
            _percent(entry.shown_total, assessment.total_max),
        ]
        sums = [total + value for total, value in zip(sums, numbers, strict=True)]
        body.append((number, name, *(_number_cell(value, decimal_separator) for value in numbers)))

    label = Cell(text=LABEL_AVERAGE, span=2, align="left", bold=True)
    if allocations:
        averages = [
            (total / len(allocations)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            for total in sums
        ]
        summary = (label, *(_number_cell(value, decimal_separator) for value in averages))
    else:
        summary = (label, *(Cell(text="-") for _ in sums))

    signatures = (
        Signature(role=ROLE_TEACHER, name=header.teacher),
        Signature(role=ROLE_DEPUTY, name=header.deputy),
        Signature(role=ROLE_REVIEWER, name=header.reviewer),
    )
    return SheetLayout(
        title=header.title,
        columns=columns,
        body=tuple(body),
        summary=summary,
        signatures=signatures,
        file_stem=file_stem(header),
        sheet_name=header.assessment_name.strip() or "Vedomost",
    )
