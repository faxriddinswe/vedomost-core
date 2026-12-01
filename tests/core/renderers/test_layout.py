"""Tests for the shared, format-independent layout."""

from decimal import Decimal

import pytest

from tests.core.builders import bsb_algebra_9, chsb_physics_7
from tests.core.renderers.conftest import HEADER, entries
from vedomost.core.models import Allocation, Student, StudentStatus
from vedomost.core.renderers.layout import (
    LABEL_ABSENT,
    LayoutError,
    SheetHeader,
    SheetLayout,
    build_layout,
)


def _texts(row: tuple[object, ...]) -> list[str]:
    return [cell.text for cell in row]  # type: ignore[attr-defined]


def test_title_follows_school_template() -> None:
    assert HEADER.title == 'Namuna maktabi Algebra fanidan 9 "B" sinfning 1-BSB natijalari'


def test_title_without_school_and_letter() -> None:
    header = SheetHeader(subject="Fizika", grade="7", assessment_name="CHSB")
    assert header.title == "Fizika fanidan 7 sinfning CHSB natijalari"


def test_bsb_columns_and_rows(bsb_layout: SheetLayout) -> None:
    titles = [column.title for column in bsb_layout.columns]
    assert titles == [
        "№",
        "O'quvchining ismi familiyasi",
        "1",
        "2",
        "3",
        "4",
        "5",
        "Jami ball",
        "%",
    ]
    assert _texts(bsb_layout.body[0]) == ["1", "Student_1", "3", "4", "3", "4", "3", "17", "68"]
    assert _texts(bsb_layout.body[2])[-2:] == ["25", "100"]
    assert not bsb_layout.landscape


def test_absent_row_spans_all_score_columns(bsb_layout: SheetLayout) -> None:
    absent = bsb_layout.body[1]
    assert _texts(absent) == ["2", "Student_2", LABEL_ABSENT]
    assert absent[-1].span == 7


def test_averages_skip_absent_students(bsb_layout: SheetLayout) -> None:
    # Present totals: 17, 25, 0 -> average 14; percents 68, 100, 0 -> 56.
    assert _texts(bsb_layout.summary)[-2:] == ["14", "56"]
    assert bsb_layout.summary[0].span == 2


def test_chsb_shows_categories_rounded_total_and_comma(chsb_layout: SheetLayout) -> None:
    titles = [column.title for column in chsb_layout.columns]
    assert titles[2:5] == ["B", "Q", "M"]
    assert _texts(chsb_layout.body[0])[2:] == ["6", "16,8", "5", "28", "70"]
    assert chsb_layout.body[0][3].value == Decimal("16.8")


def test_dot_separator_option() -> None:
    chsb = chsb_physics_7()
    layout = build_layout(chsb, HEADER, entries(chsb, [28]), decimal_separator=".")
    assert layout.body[0][3].text == "16.8"


def test_signatures_and_file_name(bsb_layout: SheetLayout) -> None:
    assert [s.text for s in bsb_layout.signatures] == [
        "Fan o'qituvchisi: (imzo) ____________ T. Teacherov",
        "MB RAHBARI: (imzo) ____________ D. Deputyev",
        "O'TIBDO': (imzo) ____________ R. Reviewerov",
    ]
    assert bsb_layout.file_stem == "vedomost_9B_Algebra_1-BSB"


def test_file_stem_drops_apostrophes_and_spaces() -> None:
    header = HEADER.model_copy(update={"subject": "Ona tili va o'qish", "letter": "G'"})
    bsb = bsb_algebra_9()
    layout = build_layout(bsb, header, entries(bsb, [17]))
    assert layout.file_stem == "vedomost_9G_Ona_tili_va_oqish_1-BSB"


def test_many_questions_switch_to_landscape() -> None:
    from vedomost.core.models import Assessment, AssessmentKind, SumMode, Task

    wide = Assessment(
        kind=AssessmentKind.BSB,
        sum_mode=SumMode.EXACT,
        tasks=tuple(Task.integer_range(str(i), 3) for i in range(1, 13)),
    )
    assert build_layout(wide, HEADER, entries(wide, [20])).landscape


def test_only_absent_students_gives_dash_averages() -> None:
    bsb = bsb_algebra_9()
    layout = build_layout(bsb, HEADER, entries(bsb, [None]))
    assert _texts(layout.summary)[1:] == ["-"] * 7


def test_refuses_invalid_allocations() -> None:
    bsb = bsb_algebra_9()
    allocation = entries(bsb, [17])[0]
    assert isinstance(allocation, Allocation)
    broken = allocation.model_copy(update={"shown_total": Decimal(16)})
    with pytest.raises(LayoutError, match="validation") as error:
        build_layout(bsb, HEADER, [broken])
    assert error.value.report is not None
    assert not error.value.report.ok


def test_refuses_unresolved_missing_scores() -> None:
    missing = Student(display_name="Student_1", status=StudentStatus.MISSING)
    with pytest.raises(LayoutError, match="absent"):
        build_layout(bsb_algebra_9(), HEADER, [missing])
