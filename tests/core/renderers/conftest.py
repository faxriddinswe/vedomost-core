"""Fixtures: small validated layouts with fake names."""

import pytest

from tests.core.builders import bsb_algebra_9, chsb_physics_7, student
from vedomost.core.allocator import allocate
from vedomost.core.models import Allocation, Assessment, Student, StudentStatus
from vedomost.core.renderers.layout import SheetEntry, SheetHeader, SheetLayout, build_layout

HEADER = SheetHeader(
    school="Namuna maktabi",
    subject="Algebra",
    grade="9",
    letter="B",
    assessment_name="1-BSB",
    teacher="T. Teacherov",
    deputy="D. Deputyev",
    reviewer="R. Reviewerov",
)


def entries(assessment: Assessment, totals: list[int | None]) -> list[SheetEntry]:
    result: list[SheetEntry] = []
    for index, total in enumerate(totals, start=1):
        if total is None:
            result.append(Student(display_name=f"Student_{index}", status=StudentStatus.ABSENT))
            continue
        allocation = allocate(
            assessment, student(total).model_copy(update={"display_name": f"Student_{index}"})
        )
        assert isinstance(allocation, Allocation)
        result.append(allocation)
    return result


@pytest.fixture
def bsb_layout() -> SheetLayout:
    bsb = bsb_algebra_9()
    return build_layout(bsb, HEADER, entries(bsb, [17, None, 25, 0]))


@pytest.fixture
def chsb_layout() -> SheetLayout:
    chsb = chsb_physics_7()
    header = HEADER.model_copy(update={"subject": "Fizika", "assessment_name": "CHSB"})
    return build_layout(chsb, header, entries(chsb, [28, 40, None]))
