"""Build small in-memory spreadsheets for reader tests (fake data only)."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence

from openpyxl import Workbook

from vedomost import synthetic

Value = str | int | float | None


def xlsx(*sheets: tuple[str, Sequence[Sequence[Value]]]) -> bytes:
    """Workbook with the given (title, rows) sheets."""
    workbook = Workbook()
    first = workbook.active
    assert first is not None
    workbook.remove(first)
    for title, rows in sheets:
        sheet = workbook.create_sheet(title)
        for r, row in enumerate(rows, start=1):
            for c, value in enumerate(row, start=1):
                if value is not None:
                    sheet.cell(row=r, column=c, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def one_sheet(rows: Sequence[Sequence[Value]], title: str = "Sheet") -> bytes:
    """Single-sheet workbook."""
    return xlsx((title, rows))


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def handmade_xlsx(sheet_xml: str, shared: Sequence[str] = (), *, absolute: bool = False) -> bytes:
    """Minimal hand-written .xlsx to exercise the raw-XML fallback reader."""
    target = "/xl/worksheets/sheet1.xml" if absolute else "worksheets/sheet1.xml"
    items = "".join(f"<si><r><t>{part}</t></r><r><t></t></r></si>" for part in shared)
    files = {
        "[Content_Types].xml": "<Types/>",
        "xl/workbook.xml": (
            f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
            '<sheet name="Jurnal" sheetId="1" r:id="rId1"/>'
            '<sheet name="Yashirin" sheetId="2" state="hidden" r:id="rId9"/>'
            "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{_PKG}">'
            f'<Relationship Id="rId1" Target="{target}"/></Relationships>'
        ),
        "xl/sharedStrings.xml": f'<sst xmlns="{_MAIN}">{items}</sst>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{_MAIN}"><sheetData>{sheet_xml}'
        "</sheetData></worksheet>",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def emaktab_journal(
    *,
    class_cell: str = "Sinf: 7-A 2026/2027 o‘quv yili",
    teacher: str = "Sinovova Dilnoza Rustam qizi",
    subject: str = "Fizika",
) -> bytes:
    """Fake e-maktab "Fan jurnali" with the real export layout (see vedomost.synthetic)."""
    return synthetic.emaktab_fan_jurnali_xlsx(class_cell, teacher=teacher, subject=subject)


def side_by_side_template() -> bytes:
    """A teacher's namuna with three tables (see vedomost.synthetic)."""
    return synthetic.vedomost_namuna_xlsx()
