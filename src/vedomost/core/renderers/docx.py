"""Render a SheetLayout as .docx (python-docx)."""

from __future__ import annotations

from io import BytesIO

from docx import Document
from docx.document import Document as DocumentType
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from docx.table import _Cell

from vedomost.core.renderers.layout import Cell, SheetLayout
from vedomost.core.renderers.style import (
    BODY_SIZE,
    FONT_NAME,
    HEADER_FILL_HEX,
    MARGIN_MM,
    TITLE_SIZE,
)

_ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER}


def _shade(cell: _Cell) -> None:
    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), HEADER_FILL_HEX)
    properties.append(shading)


def _fill(target: _Cell, cell: Cell, *, bold: bool = False, shade: bool = False) -> None:
    target.text = ""
    paragraph = target.paragraphs[0]
    paragraph.alignment = _ALIGN[cell.align]
    paragraph.paragraph_format.space_after = Pt(0)
    run = paragraph.add_run(cell.text)
    run.bold = bold or cell.bold
    target.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    if shade:
        _shade(target)


def _write_layout(document: DocumentType, layout: SheetLayout, *, first: bool) -> None:
    """One vedomost on its own page(s): a new section keeps its own orientation."""
    section = document.sections[0] if first else document.add_section(WD_SECTION.NEW_PAGE)
    short, long = Mm(210), Mm(297)
    if layout.landscape:
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = long, short
    else:
        section.orientation = WD_ORIENT.PORTRAIT
        section.page_width, section.page_height = short, long
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Mm(MARGIN_MM))

    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_run = title.add_run(layout.title)
    title_run.bold = True
    title_run.font.size = Pt(TITLE_SIZE)

    column_count = len(layout.columns)
    rows = [tuple(Cell(text=c.title) for c in layout.columns), *layout.body, layout.summary]
    table = document.add_table(rows=len(rows), cols=column_count)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    page_width = section.page_width - section.left_margin - section.right_margin  # type: ignore[operator]
    total_units = sum(column.width for column in layout.columns)
    widths = [int(page_width * column.width / total_units) for column in layout.columns]

    for row_index, cells in enumerate(rows):
        table_row = table.rows[row_index]
        is_header = row_index == 0
        is_summary = row_index == len(rows) - 1
        # `row.cells` rebuilds the whole row on every access: take it once per row.
        row_cells = table_row.cells
        for index, width in enumerate(widths):
            row_cells[index].width = width
        column = 0
        for cell in cells:
            target = row_cells[column]
            if cell.span > 1:
                target = target.merge(row_cells[column + cell.span - 1])
            _fill(target, cell, bold=is_header or is_summary, shade=is_header)
            column += cell.span

    document.add_paragraph()
    for signature in layout.signatures:
        paragraph = document.add_paragraph(signature.text)
        paragraph.paragraph_format.space_after = Pt(10)


def render_docx(*layouts: SheetLayout) -> bytes:
    """Return the document bytes: one section (new page) per layout."""
    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = FONT_NAME
    normal.font.size = Pt(BODY_SIZE)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT_NAME)
    for index, layout in enumerate(layouts):
        _write_layout(document, layout, first=index == 0)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
