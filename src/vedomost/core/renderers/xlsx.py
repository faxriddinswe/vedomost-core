"""Render a SheetLayout as .xlsx (openpyxl). Numbers stay numeric so Excel can compute."""

from __future__ import annotations

import re
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet

from vedomost.core.renderers.layout import Cell, SheetLayout
from vedomost.core.renderers.style import (
    BODY_SIZE,
    FONT_NAME,
    HEADER_FILL_HEX,
    MARGIN_INCHES,
    TITLE_SIZE,
)

_THIN = Side(style="thin", color="000000")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEADER_FILL = PatternFill("solid", fgColor=HEADER_FILL_HEX)


def _font(bold: bool = False, size: int = BODY_SIZE) -> Font:
    return Font(name=FONT_NAME, size=size, bold=bold)


def _write_row(
    sheet: Worksheet, row: int, cells: tuple[Cell, ...], *, bold: bool = False, fill: bool = False
) -> None:
    column = 1
    for cell in cells:
        target = sheet.cell(row=row, column=column)
        target.value = cell.value if cell.value is not None else cell.text
        target.font = _font(bold=bold or cell.bold)
        target.alignment = Alignment(
            horizontal=cell.align,
            vertical="center",
            wrap_text=True,
            indent=1 * (cell.align == "left"),
        )
        last = column + cell.span - 1
        for col in range(column, last + 1):
            sheet.cell(row=row, column=col).border = _BORDER
            if fill:
                sheet.cell(row=row, column=col).fill = _HEADER_FILL
        if cell.span > 1:
            sheet.merge_cells(start_row=row, start_column=column, end_row=row, end_column=last)
        column = last + 1


_BAD_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")


def _sheet_title(layout: SheetLayout, used: set[str]) -> str:
    """Excel sheet names: at most 31 characters, none of ``\\ / * ? : [ ]``, unique."""
    base = _BAD_SHEET_CHARS.sub("", layout.sheet_name).strip() or "Vedomost"
    title, number = base[:31], 2
    while title.lower() in used:
        suffix = f" ({number})"
        title = f"{base[: 31 - len(suffix)]}{suffix}"
        number += 1
    used.add(title.lower())
    return title


def _fill_sheet(sheet: Worksheet, layout: SheetLayout) -> None:
    width = len(layout.columns)
    last_col = get_column_letter(width)

    for index, column in enumerate(layout.columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = column.width

    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
    title = sheet.cell(row=1, column=1, value=layout.title)
    title.font = _font(bold=True, size=TITLE_SIZE)
    title.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 42

    header_row = 3
    _write_row(
        sheet,
        header_row,
        tuple(Cell(text=column.title) for column in layout.columns),
        bold=True,
        fill=True,
    )
    sheet.row_dimensions[header_row].height = 32

    row = header_row + 1
    for body_row in layout.body:
        _write_row(sheet, row, body_row)
        row += 1
    _write_row(sheet, row, layout.summary, bold=True)

    row += 2
    for signature in layout.signatures:
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=width)
        cell = sheet.cell(row=row, column=1, value=signature.text)
        cell.font = _font()
        cell.alignment = Alignment(horizontal="left", vertical="center")
        row += 2

    sheet.print_area = f"A1:{last_col}{row - 1}"
    sheet.print_title_rows = f"{header_row}:{header_row}"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "landscape" if layout.landscape else "portrait"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.print_options.horizontalCentered = True
    for side in ("left", "right", "top", "bottom"):
        setattr(sheet.page_margins, side, MARGIN_INCHES)
    sheet.freeze_panes = f"A{header_row + 1}"


def render_xlsx(*layouts: SheetLayout) -> bytes:
    """Return the workbook bytes: one worksheet per layout."""
    workbook = Workbook()
    first = workbook.active
    if first is None:  # pragma: no cover - a new workbook always has an active sheet
        raise RuntimeError("workbook has no active sheet")
    used: set[str] = set()
    for index, layout in enumerate(layouts):
        sheet = first if index == 0 else workbook.create_sheet()
        sheet.title = _sheet_title(layout, used)
        _fill_sheet(sheet, layout)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
