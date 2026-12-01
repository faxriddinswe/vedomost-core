"""Extract text from a rubric .docx (python-docx), paragraphs and tables in order."""

from __future__ import annotations

import io
import zipfile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table

from vedomost.core.readers.errors import ReaderError, ReaderErrorCode, check_size
from vedomost.core.readers.zipsafe import is_zip, open_zip


def is_docx(data: bytes) -> bool:
    """Zip container holding ``word/document.xml``."""
    if not is_zip(data):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


#: Bounds for hostile files: rubrics are a few pages. `row.cells` of a row inside a long
#: vertical merge walks up the merge chain, so the row count must stay small.
MAX_TABLE_ROWS = 300
MAX_BLOCKS = 20_000
MAX_TEXT_CHARS = 500_000


def _table_lines(table: Table) -> list[str]:
    lines = []
    for index, row in enumerate(table.rows):
        if index >= MAX_TABLE_ROWS:
            break
        cells: list[str] = []
        try:
            row_cells = row.cells
        except RecursionError:  # absurd vertical-merge chain
            continue
        for cell in row_cells:
            text = " ".join(cell.text.split())
            if text and (not cells or cells[-1] != text):  # merged cells repeat
                cells.append(text)
        if cells:
            lines.append(" | ".join(cells))
    return lines


def docx_text(data: bytes) -> str:
    """Plain text of the document body in reading order."""
    check_size(data)
    open_zip(data).close()
    try:
        document = Document(io.BytesIO(data))
    except (PackageNotFoundError, KeyError, ValueError, zipfile.BadZipFile) as error:
        raise ReaderError(ReaderErrorCode.UNREADABLE, type(error).__name__) from error
    lines: list[str] = []
    size = 0
    for count, block in enumerate(document.iter_inner_content()):
        if count >= MAX_BLOCKS or size >= MAX_TEXT_CHARS:
            break
        new = _table_lines(block) if isinstance(block, Table) else [block.text]
        lines.extend(new)
        size += sum(len(line) + 1 for line in new)
    return "\n".join(lines)[:MAX_TEXT_CHARS]
