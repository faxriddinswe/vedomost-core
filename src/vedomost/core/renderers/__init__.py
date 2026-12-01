"""Vedomost renderers: one shared layout, three output formats."""

from collections.abc import Sequence
from enum import StrEnum

from vedomost.core.renderers.layout import SheetLayout

#: Same bound as ``job.MAX_JOBS_PER_FILE``; keeps unique-sheet-name search and page building linear.
MAX_LAYOUTS_PER_FILE = 30


class OutputFormat(StrEnum):
    """File formats the teacher can choose (ADR-012)."""

    XLSX = "xlsx"
    DOCX = "docx"
    PDF = "pdf"

    @property
    def mime_type(self) -> str:
        """Content type for sending the file."""
        return {
            OutputFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            OutputFormat.DOCX: (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
            OutputFormat.PDF: "application/pdf",
        }[self]


def render(layout: SheetLayout, output_format: OutputFormat) -> bytes:
    """Render ``layout`` in the requested format."""
    return render_many([layout], output_format)


def render_many(layouts: Sequence[SheetLayout], output_format: OutputFormat) -> bytes:
    """Render several vedomosts into one file: sheets (xlsx) or page-separated sections."""
    if not layouts:
        raise ValueError("nothing to render")
    if len(layouts) > MAX_LAYOUTS_PER_FILE:
        raise ValueError(f"at most {MAX_LAYOUTS_PER_FILE} vedomosts per file")
    if output_format is OutputFormat.XLSX:
        from vedomost.core.renderers.xlsx import render_xlsx

        return render_xlsx(*layouts)
    if output_format is OutputFormat.DOCX:
        from vedomost.core.renderers.docx import render_docx

        return render_docx(*layouts)
    from vedomost.core.renderers.pdf import render_pdf

    return render_pdf(*layouts)
