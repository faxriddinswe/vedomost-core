"""Low-level spreadsheet loading: calamine, raw-XML fallback, safety limits."""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal

import pytest
from python_calamine import CalamineError, PasswordError

from tests.core.readers.helpers import handmade_xlsx, one_sheet, xlsx
from vedomost import synthetic
from vedomost.core.readers import errors, workbook
from vedomost.core.readers.errors import ReaderError, ReaderErrorCode
from vedomost.core.readers.workbook import load_grids


def test_numbers_become_decimals_and_text_is_trimmed() -> None:
    data = one_sheet([["  Ism   Familiya ", 17, 16.8, "16,8", True, None, ""]])
    (grid,) = load_grids(data)
    assert grid.rows == (("Ism Familiya", Decimal(17), Decimal("16.8"), "16,8", "TRUE"),)


def test_trailing_empty_rows_and_columns_are_trimmed() -> None:
    (grid,) = load_grids(one_sheet([["a", None], [None, None], ["b"], [None]]))
    assert grid.rows == (("a",), (None,), ("b",))


def test_dates_are_iso_text() -> None:
    import datetime as dt

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet["A1"] = dt.date(2026, 9, 2)
    buffer = io.BytesIO()
    book.save(buffer)
    (grid,) = load_grids(buffer.getvalue())
    assert grid.rows[0][0] is not None
    assert str(grid.rows[0][0]).startswith("2026-09-02")


def test_all_sheets_in_order() -> None:
    grids = load_grids(xlsx(("A", [["x"]]), ("B", [["y"]])))
    assert [g.name for g in grids] == ["A", "B"]
    assert all(g.visible for g in grids)


def test_xml_reader_matches_calamine_on_synthetic_files() -> None:
    for data in (synthetic.emaktab_journal_xlsx(), synthetic.emaktab_chsb_xlsx()):
        assert workbook._load_xml(data) == workbook._load_calamine(data)


def test_xml_reader_handles_inline_rich_bool_and_error_cells() -> None:
    sheet = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>inline</t></is></c>'
        '<c r="C1" t="b"><v>1</v></c><c r="D1" t="e"><v>#DIV/0!</v></c></row>'
        '<row r="3"><c r="B3"><v>16.800000000000001</v></c><c r="C3" t="str"><v>x</v></c>'
        '<c r="D3"><v>oops</v></c><c r="E3"/><c r="ZZZZ9"><v>1</v></c><c r="bad"><v>1</v></c></row>'
    )
    (grid,) = workbook._load_xml(handmade_xlsx(sheet, ["Rich"], absolute=True))
    assert grid.name == "Jurnal"
    assert grid.rows[0] == ("Rich", "inline", "TRUE", "#DIV/0!")
    assert grid.rows[2][1:4] == (Decimal("16.8"), "x", "oops")


def test_falls_back_to_xml_when_calamine_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(data: bytes) -> object:
        raise CalamineError("styles are broken")

    monkeypatch.setattr(workbook, "_load_calamine", broken)
    grids = load_grids(synthetic.emaktab_chsb_xlsx())
    assert grids[0].name == "7-A sinf"


def test_unreadable_when_both_engines_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(data: bytes) -> object:
        raise CalamineError("broken")

    monkeypatch.setattr(workbook, "_load_calamine", broken)
    data = handmade_xlsx("<row><c r='A1' t='s'><v>x</v></c></row>")
    with pytest.raises(ReaderError) as info:
        load_grids(data)
    assert info.value.code is ReaderErrorCode.UNREADABLE


def test_password_protected_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(data: bytes) -> object:
        raise PasswordError("locked")

    monkeypatch.setattr(workbook, "_load_calamine", locked)
    with pytest.raises(ReaderError) as info:
        load_grids(synthetic.emaktab_chsb_xlsx())
    assert info.value.code is ReaderErrorCode.ENCRYPTED


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", ReaderErrorCode.UNREADABLE),
        (b"just some text, not a spreadsheet", ReaderErrorCode.UNSUPPORTED),
        (b"PK\x03\x04 broken zip", ReaderErrorCode.UNREADABLE),
    ],
)
def test_bad_files(data: bytes, code: ReaderErrorCode) -> None:
    with pytest.raises(ReaderError) as info:
        load_grids(data)
    assert info.value.code is code


def test_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(errors, "MAX_FILE_BYTES", 10)
    with pytest.raises(ReaderError) as info:
        load_grids(synthetic.emaktab_chsb_xlsx())
    assert info.value.code is ReaderErrorCode.TOO_LARGE


def test_zip_bomb_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from vedomost.core.readers import zipsafe

    monkeypatch.setattr(zipsafe, "MAX_UNZIPPED_BYTES", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/bomb.xml", b"0" * 1001)
    with pytest.raises(ReaderError) as info:
        load_grids(buffer.getvalue())
    assert info.value.code is ReaderErrorCode.TOO_LARGE


def test_too_many_zip_members(monkeypatch: pytest.MonkeyPatch) -> None:
    from vedomost.core.readers import zipsafe

    monkeypatch.setattr(zipsafe, "MAX_ZIP_MEMBERS", 2)
    with pytest.raises(ReaderError) as info:
        load_grids(synthetic.emaktab_chsb_xlsx())
    assert info.value.code is ReaderErrorCode.TOO_LARGE


def test_workbook_without_worksheets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workbook, "_load_calamine", lambda data: [])
    with pytest.raises(ReaderError) as info:
        load_grids(synthetic.emaktab_chsb_xlsx())
    assert info.value.code is ReaderErrorCode.UNREADABLE


def test_error_message_has_no_content() -> None:
    error = ReaderError(ReaderErrorCode.UNSUPPORTED)
    assert str(error) == "unsupported"
