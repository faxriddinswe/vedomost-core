"""Read a teacher's blank vedomost template (Excel or Word) — user request 2026-11-17.

A template has a header row with question columns "1, 2, …, N" (BSB) or "B, Q, M"
(CHSB), usually followed by "Jami ball". Some templates also carry a row of maxima
under the header. We read the structure only; names/scores in templates are ignored.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from vedomost.core.models import AssessmentKind
from vedomost.core.numbers import parse_score
from vedomost.core.readers.errors import ReaderError, ReaderErrorCode, check_size
from vedomost.core.readers.workbook import CellValue, load_grids
from vedomost.core.readers.zipsafe import open_zip

_CATEGORY = {"B": "B", "Q": "Q", "M": "M", "Б": "B", "Қ": "Q", "К": "Q", "М": "M"}
_MAX_TABLES = 20
_MAX_ROWS = 30  # structures_from_rows reads the first 30 rows (+2 for the maxima row)
_ROWS_READ = _MAX_ROWS + 2
_MAX_COLUMNS = 200
_MAX_ROW = re.compile(r"(max|maks|eng yuqori|ball)", re.IGNORECASE)


class TemplateInfo(BaseModel):
    """Structure found in a template."""

    model_config = ConfigDict(frozen=True)

    kind: AssessmentKind
    columns: tuple[str, ...]  # "1".."N" or "B","Q","M"
    maxima: tuple[Decimal, ...] | None  # one per column, when the template states them


def _text(cell: CellValue | str) -> str:
    if cell is None:
        return ""
    if isinstance(cell, Decimal):
        return str(int(cell)) if cell == cell.to_integral_value() else str(cell)
    return " ".join(str(cell).split())


def _questions(row: Sequence[str], begin: int = 0) -> tuple[int, list[str]] | None:
    """Start index and labels of the first run "1,2,3…" or B/Q/M at or after ``begin``."""
    for start in range(begin, len(row)):
        cell = row[start]
        if cell == "1":
            labels = []
            for offset, value in enumerate(row[start:], start=1):
                if value != str(offset):
                    break
                labels.append(value)
            if len(labels) >= 2:
                return start, labels
        letter = _CATEGORY.get(cell.strip().upper())
        if letter is not None:
            labels = []
            for value in row[start:]:
                mapped = _CATEGORY.get(value.strip().upper())
                if mapped is None:
                    break
                labels.append(mapped)
            if len(labels) >= 2 and len(set(labels)) == len(labels):
                return start, labels
    return None


def _maxima(
    rows: Sequence[Sequence[str]], header: int, start: int, count: int
) -> tuple[Decimal, ...] | None:
    """A row right under the header with a number in every question column."""
    for row in rows[header + 1 : header + 3]:
        cells = list(row) + [""] * (start + count - len(row))
        values = cells[start : start + count]
        label = " ".join(cells[:start])
        try:
            numbers = tuple(parse_score(v) for v in values)
        except ValueError:
            continue
        if all(n > 0 for n in numbers) and (_MAX_ROW.search(label) or not label.strip()):
            return numbers
    return None


def structures_from_rows(rows: Sequence[Sequence[str]]) -> list[TemplateInfo]:
    """Every question table in the first 30 rows (a sheet may hold several side by side)."""
    found: list[TemplateInfo] = []
    for index, row in enumerate(rows[:_MAX_ROWS]):
        begin = 0
        while (hit := _questions(row, begin)) is not None:
            start, labels = hit
            kind = AssessmentKind.BSB if labels[0].isdigit() else AssessmentKind.CHSB
            info = TemplateInfo(
                kind=kind,
                columns=tuple(labels),
                maxima=_maxima(rows, index, start, len(labels)),
            )
            if all((i.kind, i.columns) != (info.kind, info.columns) for i in found):
                found.append(info)
            begin = start + len(labels)
    return found


def structure_from_rows(rows: Sequence[Sequence[str]]) -> TemplateInfo | None:
    """The first question table, if any."""
    found = structures_from_rows(rows)
    return found[0] if found else None


def _unique(infos: Sequence[TemplateInfo]) -> list[TemplateInfo]:
    result: list[TemplateInfo] = []
    for info in infos:
        if all(
            (i.kind, i.columns, i.maxima) != (info.kind, info.columns, info.maxima) for i in result
        ):
            result.append(info)
    return result


def excel_templates(data: bytes) -> list[TemplateInfo]:
    """Every template table in every sheet of a workbook."""
    found: list[TemplateInfo] = []
    for grid in load_grids(data):
        found += structures_from_rows(
            [[_text(cell) for cell in row] for row in grid.rows[:_ROWS_READ]]
        )
    return _unique(found)


def excel_template(data: bytes) -> TemplateInfo | None:
    """The first template table of a workbook."""
    found = excel_templates(data)
    return found[0] if found else None


def docx_templates(data: bytes) -> list[TemplateInfo]:
    """Every template table of a Word document (first tables, first rows and columns only)."""
    from docx import Document

    check_size(data)
    open_zip(data).close()  # zip-bomb checks before python-docx touches it
    try:
        document = Document(io.BytesIO(data))
    except Exception as error:  # python-docx raises several unrelated types
        raise ReaderError(ReaderErrorCode.UNREADABLE, type(error).__name__) from error
    found: list[TemplateInfo] = []
    for table in document.tables[:_MAX_TABLES]:
        rows: list[list[str]] = []
        for row in table.rows[:_ROWS_READ]:
            try:
                rows.append([_text(cell.text) for cell in row.cells[:_MAX_COLUMNS]])
            except RecursionError:  # absurd vertical-merge chain
                rows.append([])
        found += structures_from_rows(rows)
    return _unique(found)


def docx_template(data: bytes) -> TemplateInfo | None:
    """The first template table of a Word document."""
    found = docx_templates(data)
    return found[0] if found else None
