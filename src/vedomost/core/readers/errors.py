"""Errors shared by all readers. Messages never contain file contents or names."""

from __future__ import annotations

from enum import StrEnum

#: Telegram bots can download files up to 20 MB; real exports are far smaller.
MAX_FILE_BYTES = 10 * 1024 * 1024
#: Guards against zip bombs in .xlsx/.docx (sum of uncompressed member sizes).
MAX_UNZIPPED_BYTES = 50 * 1024 * 1024
MAX_ZIP_MEMBERS = 2000


class ReaderErrorCode(StrEnum):
    """Why a file could not be read."""

    TOO_LARGE = "too_large"
    UNSUPPORTED = "unsupported"
    UNREADABLE = "unreadable"
    ENCRYPTED = "encrypted"
    SHEET_NOT_FOUND = "sheet_not_found"
    COLUMN_NOT_FOUND = "column_not_found"


class ReaderError(Exception):
    """Structured reader failure; ``code`` is safe to log."""

    def __init__(self, code: ReaderErrorCode, detail: str = "") -> None:
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code
        self.detail = detail


def check_size(data: bytes) -> None:
    """Reject empty or oversized uploads."""
    if not data:
        raise ReaderError(ReaderErrorCode.UNREADABLE, "empty file")
    if len(data) > MAX_FILE_BYTES:
        raise ReaderError(ReaderErrorCode.TOO_LARGE, f"limit is {MAX_FILE_BYTES} bytes")
