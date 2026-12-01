"""Round-trip tests: render each format and read it back."""

from decimal import Decimal
from io import BytesIO

import pytest
from docx import Document
from openpyxl import load_workbook
from pypdf import PdfReader

from vedomost.core.renderers import OutputFormat, render
from vedomost.core.renderers.layout import SheetLayout


def test_xlsx_structure(bsb_layout: SheetLayout) -> None:
    sheet = load_workbook(BytesIO(render(bsb_layout, OutputFormat.XLSX))).active
    assert sheet is not None
    assert sheet["A1"].value == bsb_layout.title
    assert sheet["A1"].font.bold
    assert sheet["A1"].font.size == 14
    assert "A1:I1" in {str(r) for r in sheet.merged_cells.ranges}
    assert [sheet.cell(row=3, column=c).value for c in (1, 2, 8)] == [
        "№",
        "O'quvchining ismi familiyasi",
        "Jami ball",
    ]
    assert sheet["C4"].value == 3  # numeric, not text
    assert sheet["H4"].value == 17
    assert sheet["C5"].value == "kelmadi"
    assert "C5:I5" in {str(r) for r in sheet.merged_cells.ranges}
    assert sheet["A4"].border.left.style == "thin"
    assert sheet["A3"].fill.fgColor.rgb.endswith("D9D9D9")
    assert sheet.page_setup.paperSize == 9  # A4 (openpyxl reads it back as int)
    assert sheet.page_setup.orientation == "portrait"
    assert sheet.print_area is not None


def test_xlsx_keeps_decimals_numeric(chsb_layout: SheetLayout) -> None:
    sheet = load_workbook(BytesIO(render(chsb_layout, OutputFormat.XLSX))).active
    assert sheet is not None
    assert Decimal(str(sheet["D4"].value)) == Decimal("16.8")


def test_xlsx_landscape_for_wide_tables(bsb_layout: SheetLayout) -> None:
    wide = bsb_layout.model_copy(
        update={"columns": bsb_layout.columns * 3}  # only width matters for orientation
    )
    sheet = load_workbook(BytesIO(render(wide, OutputFormat.XLSX))).active
    assert sheet is not None
    assert sheet.page_setup.orientation == "landscape"


def test_docx_structure(bsb_layout: SheetLayout) -> None:
    document = Document(BytesIO(render(bsb_layout, OutputFormat.DOCX)))
    assert document.paragraphs[0].text == bsb_layout.title
    table = document.tables[0]
    assert len(table.rows) == 1 + len(bsb_layout.body) + 1
    assert table.rows[1].cells[2].text == "3"
    assert table.rows[2].cells[2].text == "kelmadi"
    assert table.rows[2].cells[8].text == "kelmadi"  # merged cell spans to the end
    texts = [p.text for p in document.paragraphs]
    assert any(t.startswith("Fan o'qituvchisi") for t in texts)


def test_docx_landscape(bsb_layout: SheetLayout) -> None:
    wide = bsb_layout.model_copy(update={"columns": bsb_layout.columns * 3})
    # A wide layout has more columns than rows provide; only the section matters here.
    narrow_rows = wide.model_copy(update={"body": (), "summary": ()})
    document = Document(BytesIO(render(narrow_rows, OutputFormat.DOCX)))
    section = document.sections[0]
    assert section.page_width is not None
    assert section.page_height is not None
    assert section.page_width > section.page_height


@pytest.mark.parametrize("layout_name", ["bsb_layout", "chsb_layout"])
def test_pdf_contains_text(layout_name: str, request: pytest.FixtureRequest) -> None:
    layout: SheetLayout = request.getfixturevalue(layout_name)
    content = render(layout, OutputFormat.PDF)
    assert content.startswith(b"%PDF")
    text = PdfReader(BytesIO(content)).pages[0].extract_text()
    assert "natijalari" in text
    assert "Student_1" in text
    assert "kelmadi" in text
    assert "№" in text


def test_pdf_shows_comma_decimals(chsb_layout: SheetLayout) -> None:
    text = PdfReader(BytesIO(render(chsb_layout, OutputFormat.PDF))).pages[0].extract_text()
    assert "16,8" in text


def test_mime_types() -> None:
    assert OutputFormat.PDF.mime_type == "application/pdf"
    assert OutputFormat.XLSX.mime_type.endswith("spreadsheetml.sheet")
    assert OutputFormat.DOCX.mime_type.endswith("wordprocessingml.document")
