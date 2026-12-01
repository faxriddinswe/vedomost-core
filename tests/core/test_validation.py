"""Validation must catch every tampered allocation, independently of the allocator."""

from decimal import Decimal
from typing import Any

import pytest

from tests.core.builders import bsb_algebra_9, chsb_physics_7, d, student
from vedomost.core.allocator import allocate
from vedomost.core.models import Allocation, Assessment
from vedomost.core.validation import IssueCode, validate_allocation, validate_sheet


def _allocation(assessment: Assessment, total: int, **known: int) -> Allocation:
    result = allocate(assessment, student(total, **known))
    assert isinstance(result, Allocation)
    return result


def _codes(assessment: Assessment, allocation: Allocation) -> set[IssueCode]:
    return {issue.code for issue in validate_allocation(assessment, allocation).issues}


def _with_value(allocation: Allocation, task_id: str, value: Decimal) -> dict[str, Any]:
    values = dict(allocation.values)
    values[task_id] = value
    return {"values": values, "true_total": sum(values.values(), Decimal(0))}


def test_valid_allocation_has_no_issues() -> None:
    bsb = bsb_algebra_9()
    assert validate_allocation(bsb, _allocation(bsb, 17)).ok


def test_value_not_allowed() -> None:
    bsb = bsb_algebra_9()
    base = _allocation(bsb, 17)
    tampered = base.model_copy(update=_with_value(base, "3", d(1)))
    assert IssueCode.VALUE_NOT_ALLOWED in _codes(bsb, tampered)


def test_value_above_max() -> None:
    bsb = bsb_algebra_9()
    base = _allocation(bsb, 17)
    tampered = base.model_copy(update=_with_value(base, "1", d(9)))
    assert IssueCode.VALUE_ABOVE_MAX in _codes(bsb, tampered)


def test_missing_and_unknown_tasks() -> None:
    bsb = bsb_algebra_9()
    base = _allocation(bsb, 17)
    values = dict(base.values)
    values["99"] = values.pop("5")
    codes = _codes(bsb, base.model_copy(update={"values": values}))
    assert {IssueCode.MISSING_TASK, IssueCode.UNKNOWN_TASK} <= codes


def test_known_value_changed() -> None:
    bsb = bsb_algebra_9()
    base = _allocation(bsb, 17, q1=0)
    swapped = dict(base.values)
    swapped["1"], swapped["2"] = swapped["2"], swapped["1"]
    assert IssueCode.KNOWN_VALUE_CHANGED in _codes(bsb, base.model_copy(update={"values": swapped}))


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("true_total", IssueCode.TRUE_TOTAL_MISMATCH),
        ("shown_total", IssueCode.SHOWN_TOTAL_MISMATCH),
    ],
)
def test_total_fields_are_checked(field: str, code: IssueCode) -> None:
    bsb = bsb_algebra_9()
    base = _allocation(bsb, 17)
    assert code in _codes(bsb, base.model_copy(update={field: d(16)}))


def test_input_total_mismatch() -> None:
    bsb = bsb_algebra_9()
    base = _allocation(bsb, 17)
    other_student = base.student.model_copy(update={"total": d(18)})
    tampered = base.model_copy(update={"student": other_student})
    assert IssueCode.INPUT_TOTAL_MISMATCH in _codes(bsb, tampered)


def test_rounded_total_is_checked_against_rounding_rule() -> None:
    chsb = chsb_physics_7()
    base = _allocation(chsb, 28)
    assert validate_allocation(chsb, base).ok
    tampered = base.model_copy(update={"shown_total": d("27.8")})
    assert IssueCode.SHOWN_TOTAL_MISMATCH in _codes(chsb, tampered)


def test_category_total_mismatch() -> None:
    chsb = chsb_physics_7()
    base = _allocation(chsb, 28)
    totals = dict(base.category_totals)
    totals["B"] = d(4)
    assert IssueCode.CATEGORY_TOTAL_MISMATCH in _codes(
        chsb, base.model_copy(update={"category_totals": totals})
    )


def test_validate_sheet_reports_row_numbers() -> None:
    bsb = bsb_algebra_9()
    good = _allocation(bsb, 17)
    bad = good.model_copy(update={"shown_total": d(16)})
    report = validate_sheet(bsb, [good, bad])
    assert not report.ok
    assert {issue.row for issue in report.issues} == {1}
