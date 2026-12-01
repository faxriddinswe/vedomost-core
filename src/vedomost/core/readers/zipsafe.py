"""Zip container checks for Office Open XML files (.xlsx, .docx)."""

from __future__ import annotations

import io
import zipfile

from vedomost.core.readers.errors import (
    MAX_UNZIPPED_BYTES,
    MAX_ZIP_MEMBERS,
    ReaderError,
    ReaderErrorCode,
)


def is_zip(data: bytes) -> bool:
    """True for zip containers (xlsx, docx, ods)."""
    return data[:4] == b"PK\x03\x04"


def open_zip(data: bytes) -> zipfile.ZipFile:
    """Open a zip after checking it cannot expand into something huge."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise ReaderError(ReaderErrorCode.UNREADABLE, "broken zip container") from error
    members = archive.infolist()
    if len(members) > MAX_ZIP_MEMBERS:
        raise ReaderError(ReaderErrorCode.TOO_LARGE, "too many zip members")
    if sum(member.file_size for member in members) > MAX_UNZIPPED_BYTES:
        raise ReaderError(ReaderErrorCode.TOO_LARGE, "uncompressed size is too large")
    return archive
