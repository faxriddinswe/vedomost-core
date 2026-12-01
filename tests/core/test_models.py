"""Tests for core domain models."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from tests.core.builders import chsb_physics_7, d
from vedomost.core.models import (
    Assessment,
    AssessmentKind,
    RoundingRule,
    Student,
    StudentStatus,
    SumMode,
    Task,
    from_units,
    to_units,
)


def test_units_round_trip() -> None:
    assert to_units(d("2.4")) == 24
    assert from_units(24) == d("2.4")
    assert str(from_units(30)) == "3"
    assert str(from_units(100)) == "10"


def test_to_units_rejects_hundredths() -> None:
    with pytest.raises(ValueError, match=r"0\.1"):
        to_units(d("2.45"))


@pytest.mark.parametrize(
    ("rule", "value", "expected"),
    [
        (RoundingRule.HALF_UP, "27.8", 28),
        (RoundingRule.HALF_UP, "28.2", 28),
        (RoundingRule.HALF_UP, "27.5", 28),
        (RoundingRule.HALF_UP, "26.5", 27),
        (RoundingRule.HALF_EVEN, "27.5", 28),
        (RoundingRule.HALF_EVEN, "26.5", 26),
    ],
)
def test_rounding_rules(rule: RoundingRule, value: str, expected: int) -> None:
    assert rule.apply(d(value)) == expected


def test_task_sorts_and_dedupes_allowed_values() -> None:
    task = Task(id="1", max_points=d(4), allowed_values=(d(4), d(0), d(2), d(2)))
    assert task.allowed_values == (d(0), d(2), d(4))


@pytest.mark.parametrize(
    ("max_points", "allowed"),
    [
        (d(4), ()),  # empty
        (d(4), (d(0), d(3))),  # max not allowed
        (d(4), (d(-1), d(4))),  # negative
        (d(4), (d("0.25"), d(4))),  # finer than 0.1
        (d(0), (d(0),)),  # non-positive max
    ],
)
def test_task_rejects_bad_structures(max_points: Decimal, allowed: tuple[Decimal, ...]) -> None:
    with pytest.raises(ValidationError):
        Task(id="1", max_points=max_points, allowed_values=allowed)


def test_assessment_total_max_and_categories() -> None:
    chsb = chsb_physics_7()
    assert chsb.total_max == 40
    assert chsb.categories == ("B", "Q", "M")
    assert chsb.task("10").category == "Q"
    with pytest.raises(KeyError):
        chsb.task("99")


def test_assessment_rejects_duplicate_ids() -> None:
    with pytest.raises(ValidationError, match="unique"):
        Assessment(
            kind=AssessmentKind.BSB,
            sum_mode=SumMode.EXACT,
            tasks=(Task.integer_range("1", 2), Task.integer_range("1", 3)),
        )


def test_chsb_requires_categories() -> None:
    with pytest.raises(ValidationError, match="category"):
        Assessment(
            kind=AssessmentKind.CHSB,
            sum_mode=SumMode.ROUNDED,
            tasks=(Task.all_or_nothing("1", d(2), "B"), Task.all_or_nothing("2", d(2))),
        )


def test_student_status_must_match_total() -> None:
    with pytest.raises(ValidationError):
        Student(display_name="Student_1")
    with pytest.raises(ValidationError):
        Student(display_name="Student_1", total=d(5), status=StudentStatus.ABSENT)
    absent = Student(display_name="Student_1", status=StudentStatus.ABSENT)
    assert absent.total is None


def test_models_are_frozen() -> None:
    task = Task.integer_range("1", 3)
    with pytest.raises(ValidationError):
        task.id = "2"
