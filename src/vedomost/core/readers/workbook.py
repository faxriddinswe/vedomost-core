"""Load any spreadsheet into plain grids of ``str | Decimal | None``.

Primary engine: python-calamine (xlsx, xls, xlsb, ods). If calamine rejects an
.xlsx (teachers' files come from Excel, Hancom Office, LibreOffice, online
converters), a minimal raw-XML reader takes over (ADR-014).
"""

from __future__ import annotations

import datetime as dt
import io
import posixpath
import re
from dataclasses import dataclass
from decimal import Decimal

from defusedxml import ElementTree
from python_calamine import (
    CalamineError,
    CalamineWorkbook,
    PasswordError,
    SheetTypeEnum,
    SheetVisibleEnum,
)

from vedomost.core.numbers import parse_score
from vedomost.core.readers.errors import ReaderError, ReaderErrorCode, check_size
from vedomost.core.readers.zipsafe import is_zip, open_zip

CellValue = str | Decimal | None
Grid = tuple[tuple[CellValue, ...], ...]

#: Hard caps: a class list is ~40 rows; anything larger is cut, not processed.
MAX_ROWS = 2000
MAX_COLUMNS = 200
#: Worksheets read from one workbook, cells kept over all of them, characters kept per cell
#: and bytes of one worksheet/shared-strings XML part (the raw-XML fallback builds a tree
#: that is ~100x the XML size). One full-size sheet (2000 x 200) is the budget.
MAX_SHEETS = 50
MAX_TOTAL_CELLS = MAX_ROWS * MAX_COLUMNS
MAX_CELL_CHARS = 1000
MAX_XML_PART_BYTES = 16 * 1024 * 1024

_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
_CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")


@dataclass(frozen=True)
class SheetGrid:
    """One worksheet as a rectangular grid (row 0 = Excel row 1)."""

    name: str
    visible: bool
    rows: Grid


def _cell(value: object) -> CellValue:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return str(value).upper()
    if isinstance(value, int | float | Decimal):
        try:
            return parse_score(value)
        except ValueError:
            return None  # NaN / infinity: treat as empty
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    text = " ".join(str(value)[: MAX_CELL_CHARS * 4].split())[:MAX_CELL_CHARS]
    return text or None


def _trim(rows: list[list[CellValue]]) -> Grid:
    rows = [row[:MAX_COLUMNS] for row in rows[:MAX_ROWS]]
    while rows and all(cell is None for cell in rows[-1]):
        rows.pop()
    width = max(
        (i + 1 for row in rows for i, cell in enumerate(row) if cell is not None), default=0
    )
    return tuple(tuple(row[:width]) + (None,) * (width - len(row[:width])) for row in rows)


def _load_calamine(data: bytes) -> list[SheetGrid]:
    workbook = CalamineWorkbook.from_filelike(io.BytesIO(data))
    grids: list[SheetGrid] = []
    for meta in workbook.sheets_metadata:
        if meta.typ != SheetTypeEnum.WorkSheet:
            continue
        if len(grids) >= MAX_SHEETS:
            raise ReaderError(ReaderErrorCode.TOO_LARGE, "too many worksheets")
        sheet = workbook.get_sheet_by_name(meta.name)
        raw = sheet.to_python(skip_empty_area=False, nrows=MAX_ROWS)
        rows = [[_cell(value) for value in row[:MAX_COLUMNS]] for row in raw]
        grids.append(
            SheetGrid(
                name=meta.name,
                visible=meta.visible == SheetVisibleEnum.Visible,
                rows=_trim(rows),
            )
        )
    return grids


def _column_index(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _text_of(element: object) -> str:
    """Concatenate all <t> descendants (rich text runs)."""
    return "".join(node.text or "" for node in element.iter(f"{{{_NS['m']}}}t"))  # type: ignore[attr-defined]


def _load_xml(data: bytes) -> list[SheetGrid]:
    """Minimal .xlsx reader: shared strings, inline strings, numbers, booleans."""
    with open_zip(data) as archive:
        names = set(archive.namelist())

        def parse(path: str) -> object:
            if archive.getinfo(path).file_size > MAX_XML_PART_BYTES:
                raise ReaderError(ReaderErrorCode.TOO_LARGE, "worksheet part is too large")
            return ElementTree.fromstring(archive.read(path))

        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = parse("xl/sharedStrings.xml")
            shared = [_text_of(si) for si in root.findall("m:si", _NS)]  # type: ignore[attr-defined]

        targets: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rels = parse("xl/_rels/workbook.xml.rels")
            for rel in rels.findall("rel:Relationship", _NS):  # type: ignore[attr-defined]
                target = rel.get("Target", "")
                path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
                targets[rel.get("Id", "")] = posixpath.normpath(path)

        workbook = parse("xl/workbook.xml")
        grids: list[SheetGrid] = []
        for sheet in workbook.findall("m:sheets/m:sheet", _NS):  # type: ignore[attr-defined]
            if len(grids) >= MAX_SHEETS:
                raise ReaderError(ReaderErrorCode.TOO_LARGE, "too many worksheets")
            path = targets.get(sheet.get(f"{{{_NS['r']}}}id", ""), "")
            if path not in names:
                continue
            cells: dict[tuple[int, int], CellValue] = {}
            for cell in parse(path).iter(f"{{{_NS['m']}}}c"):  # type: ignore[attr-defined]
                match = _CELL_REF.match(cell.get("r", ""))
                if not match:
                    continue
                row, col = int(match.group(2)) - 1, _column_index(match.group(1))
                if row >= MAX_ROWS or col >= MAX_COLUMNS:
                    continue
                kind = cell.get("t", "n")
                value_node = cell.find("m:v", _NS)
                raw = value_node.text if value_node is not None else None
                value: CellValue
                if kind == "s" and raw is not None:
                    value = _cell(shared[int(raw)] if int(raw) < len(shared) else None)
                elif kind == "inlineStr":
                    value = _cell(_text_of(cell))
                elif kind == "b" and raw is not None:
                    value = _cell(raw == "1")
                elif kind in ("str", "e") or raw is None:
                    value = _cell(raw)
                else:
                    try:
                        value = _cell(float(raw))
                    except ValueError:
                        value = _cell(raw)
                cells[(row, col)] = value
            height = max((r + 1 for r, _ in cells), default=0)
            width = max((c + 1 for _, c in cells), default=0)
            rows = [[cells.get((r, c)) for c in range(width)] for r in range(height)]
            grids.append(
                SheetGrid(
                    name=sheet.get("name", f"Sheet{len(grids) + 1}"),
                    visible=sheet.get("state", "visible") == "visible",
                    rows=_trim(rows),
                )
            )
    return grids


def load_grids(data: bytes) -> list[SheetGrid]:
    """Read every worksheet. Raises ``ReaderError`` for unreadable files."""
    check_size(data)
    if is_zip(data):
        open_zip(data).close()  # zip-bomb checks before any engine touches it
    try:
        grids = _load_calamine(data)
    except PasswordError as error:
        raise ReaderError(ReaderErrorCode.ENCRYPTED, "password-protected workbook") from error
    except (CalamineError, ValueError, OSError, RuntimeError) as error:
        if not is_zip(data):
            raise ReaderError(ReaderErrorCode.UNSUPPORTED, "not a spreadsheet") from error
        try:
            grids = _load_xml(data)
        except ReaderError:
            raise
        except Exception as xml_error:
            raise ReaderError(ReaderErrorCode.UNREADABLE, type(xml_error).__name__) from error
    if not grids:
        raise ReaderError(ReaderErrorCode.UNREADABLE, "no worksheets")
    if sum(len(grid.rows) * (len(grid.rows[0]) if grid.rows else 0) for grid in grids) > (
        MAX_TOTAL_CELLS
    ):
        raise ReaderError(ReaderErrorCode.TOO_LARGE, "too many cells in the workbook")
    return grids
