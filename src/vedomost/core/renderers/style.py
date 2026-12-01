"""Shared visual style (vedomost-template skill): clean, standard, medium-size fonts."""

from importlib.resources import files
from pathlib import Path

FONT_NAME = "Calibri"  # xlsx / docx (rendered by Excel / Word)
BODY_SIZE = 11
TITLE_SIZE = 14
HEADER_FILL_HEX = "D9D9D9"  # light grey header row
MARGIN_INCHES = 0.5
MARGIN_MM = 12.7

# PDF needs an embedded font with Uzbek characters and "№". Calibri cannot be
# redistributed, so PDFs use the bundled Liberation Sans (SIL OFL 1.1, ADR-013).
PDF_FONT = "LiberationSans"
PDF_FONT_BOLD = "LiberationSans-Bold"


def font_path(file_name: str) -> Path:
    """Absolute path of a bundled font file."""
    return Path(str(files("vedomost.core.renderers").joinpath("fonts", file_name)))
