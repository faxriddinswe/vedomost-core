"""Readers: teacher spreadsheets and rubric files → plain data (no LLM, no I/O besides bytes)."""

from vedomost.core.readers.errors import ReaderError, ReaderErrorCode
from vedomost.core.readers.excel import (
    ScoreSheet,
    SheetPreview,
    WorkbookPreview,
    inspect_excel,
    read_scores,
)
from vedomost.core.readers.rubric import RubricDraft, parse_rubric, parse_rubric_text

__all__ = [
    "ReaderError",
    "ReaderErrorCode",
    "RubricDraft",
    "ScoreSheet",
    "SheetPreview",
    "WorkbookPreview",
    "inspect_excel",
    "parse_rubric",
    "parse_rubric_text",
    "read_scores",
]
