"""Extract text from a rubric PDF (pypdf). Garbled math text is expected; the
agent may fall back to page images in Phase 5."""

from __future__ import annotations

import io

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from vedomost.core.readers.errors import ReaderError, ReaderErrorCode, check_size

MAX_PAGES = 30


def is_pdf(data: bytes) -> bool:
    """PDF magic bytes (allowing a little leading junk)."""
    return b"%PDF-" in data[:1024]


def pdf_text(data: bytes) -> str:
    """Plain text of all pages, pages separated by newlines."""
    check_size(data)
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ReaderError(ReaderErrorCode.ENCRYPTED, "password-protected PDF")
        if len(reader.pages) > MAX_PAGES:
            raise ReaderError(ReaderErrorCode.TOO_LARGE, f"more than {MAX_PAGES} pages")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except ReaderError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as error:
        raise ReaderError(ReaderErrorCode.UNREADABLE, type(error).__name__) from error
