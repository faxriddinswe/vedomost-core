"""Render a SheetLayout as .pdf (reportlab) with an embedded Unicode font."""

from __future__ import annotations

from functools import cache
from io import BytesIO
from typing import Any, Literal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from vedomost.core.renderers.layout import Cell, SheetLayout
from vedomost.core.renderers.style import (
    BODY_SIZE,
    HEADER_FILL_HEX,
    MARGIN_MM,
    PDF_FONT,
    PDF_FONT_BOLD,
    TITLE_SIZE,
    font_path,
)


@cache
def _register_fonts() -> None:
    pdfmetrics.registerFont(TTFont(PDF_FONT, str(font_path("LiberationSans-Regular.ttf"))))
    pdfmetrics.registerFont(TTFont(PDF_FONT_BOLD, str(font_path("LiberationSans-Bold.ttf"))))


def _style(
    name: str,
    *,
    bold: bool = False,
    size: int = BODY_SIZE,
    align: Literal["left", "center"] = "center",
) -> ParagraphStyle:
    return ParagraphStyle(
        name,
        fontName=PDF_FONT_BOLD if bold else PDF_FONT,
        fontSize=size,
        leading=size * 1.25,
        alignment=TA_LEFT if align == "left" else TA_CENTER,
    )


def _paragraph(cell: Cell, *, bold: bool) -> Paragraph:
    style = _style(f"cell-{bold}-{cell.align}", bold=bold or cell.bold, align=cell.align)
    return Paragraph(escape(cell.text), style)


def _expand(
    cells: tuple[Cell, ...], row: int, *, bold: bool
) -> tuple[list[Any], list[tuple[Any, ...]]]:
    """Table row with placeholders for spanned columns, plus SPAN commands."""
    values: list[Any] = []
    spans: list[tuple[Any, ...]] = []
    for cell in cells:
        start = len(values)
        values.append(_paragraph(cell, bold=bold))
        values.extend([""] * (cell.span - 1))
        if cell.span > 1:
            spans.append(("SPAN", (start, row), (start + cell.span - 1, row)))
    return values, spans


def _story(layout: SheetLayout, page: tuple[float, float]) -> list[Any]:
    """Flowables of one vedomost for a page of the given size."""
    margin = MARGIN_MM * mm
    rows = [tuple(Cell(text=c.title) for c in layout.columns), *layout.body, layout.summary]
    data: list[list[Any]] = []
    commands: list[tuple[Any, ...]] = [
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(f"#{HEADER_FILL_HEX}")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for index, cells in enumerate(rows):
        bold = index in (0, len(rows) - 1)
        values, spans = _expand(cells, index, bold=bold)
        data.append(values)
        commands.extend(spans)

    available = page[0] - 2 * margin
    total_units = sum(column.width for column in layout.columns)
    widths = [available * column.width / total_units for column in layout.columns]
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle(commands))

    story: list[Any] = [
        Paragraph(escape(layout.title), _style("title", bold=True, size=TITLE_SIZE)),
        Spacer(1, 6 * mm),
        table,
        Spacer(1, 10 * mm),
    ]
    for signature in layout.signatures:
        story.append(Paragraph(escape(signature.text), _style("signature", align="left")))
        story.append(Spacer(1, 5 * mm))
    return story


def render_pdf(*layouts: SheetLayout) -> bytes:
    """Return the PDF bytes: every layout starts on a new page (own orientation)."""
    _register_fonts()
    buffer = BytesIO()
    margin = MARGIN_MM * mm
    sizes = {False: A4, True: landscape(A4)}
    document = BaseDocTemplate(
        buffer,
        pagesize=sizes[layouts[0].landscape],
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title=layouts[0].file_stem,
    )
    # The first template is the one used for the first page.
    order = sorted(
        {layout.landscape for layout in layouts}, key=lambda x: x != layouts[0].landscape
    )
    document.addPageTemplates(
        [
            PageTemplate(
                id="land" if is_land else "port",
                frames=[
                    Frame(
                        margin,
                        margin,
                        sizes[is_land][0] - 2 * margin,
                        sizes[is_land][1] - 2 * margin,
                        leftPadding=0,
                        rightPadding=0,
                        topPadding=0,
                        bottomPadding=0,
                    )
                ],
                pagesize=sizes[is_land],
            )
            for is_land in order
        ]
    )
    story: list[Any] = []
    for index, layout in enumerate(layouts):
        if index:
            story.extend([NextPageTemplate("land" if layout.landscape else "port"), PageBreak()])
        story.extend(_story(layout, sizes[layout.landscape]))
    document.build(story)
    return buffer.getvalue()
