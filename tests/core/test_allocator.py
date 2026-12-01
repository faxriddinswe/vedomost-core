"""Unit tests for the allocator: worked examples and edge cases."""

from collections.abc import Callable

import pytest

from tests.core.builders import bsb_algebra_9, chsb_physics_7, d, student
from vedomost.core.allocator import allocate
from vedomost.core.models import (
    Allocation,
    Assessment,
    AssessmentKind,
    Infeasible,
    InfeasibleReason,
    RoundingRule,
    Student,
    StudentStatus,
    SumMode,
    Task,
)
from vedomost.core.validation import validate_allocation


def _ok(assessment: Assessment, result: Allocation | Infeasible) -> Allocation:
    assert isinstance(result, Allocation), result
    assert validate_allocation(assessment, result).ok
    return result


def _values(result: Allocation) -> list[str]:
    return [str(value) for value in result.values.values()]


# --- worked examples (the domain rules) ---------------------------------------------


def test_bsb_17_of_25_matches_worked_example() -> None:
    result = _ok(bsb_algebra_9(), allocate(bsb_algebra_9(), student(17)))
    assert _values(result) == ["3", "4", "3", "4", "3"]
    assert result.true_total == result.shown_total == 17


def test_chsb_28_of_40_matches_worked_example() -> None:
    chsb = chsb_physics_7()
    result = _ok(chsb, allocate(chsb, student(28)))
    assert {k: str(v) for k, v in result.category_totals.items()} == {
        "B": "6",
        "Q": "16.8",
        "M": "5",
    }
    assert result.true_total == d("27.8")
    assert result.shown_total == 28


def test_chsb_marks_earliest_questions_correct_within_a_category() -> None:
    chsb = chsb_physics_7()
    result = _ok(chsb, allocate(chsb, student(28)))
    correct_q = [t.id for t in chsb.tasks if t.category == "Q" and result.values[t.id] > 0]
    assert correct_q == ["2", "3", "5", "7", "9", "10", "11"]
    correct_m = [t.id for t in chsb.tasks if t.category == "M" and result.values[t.id] > 0]
    assert correct_m == ["8"]


# --- edge cases ----------------------------------------------------------------------


@pytest.mark.parametrize("builder", [bsb_algebra_9, chsb_physics_7])
def test_total_zero_gives_all_zeros(builder: Callable[[], Assessment]) -> None:
    assessment = builder()
    result = _ok(assessment, allocate(assessment, student(0)))
    assert all(value == 0 for value in result.values.values())


@pytest.mark.parametrize("builder", [bsb_algebra_9, chsb_physics_7])
def test_total_max_gives_all_max(builder: Callable[[], Assessment]) -> None:
    assessment = builder()
    result = _ok(assessment, allocate(assessment, student(int(assessment.total_max))))
    assert all(result.values[t.id] == t.max_points for t in assessment.tasks)


def test_odd_total_with_even_only_questions_is_infeasible() -> None:
    even = Assessment(
        kind=AssessmentKind.BSB,
        sum_mode=SumMode.EXACT,
        tasks=tuple(
            Task(id=str(i), max_points=d(4), allowed_values=(d(0), d(2), d(4))) for i in (1, 2)
        ),
    )
    result = allocate(even, student(3))
    assert isinstance(result, Infeasible)
    assert result.reason is InfeasibleReason.TOTAL_UNREACHABLE
    assert (result.nearest_below, result.nearest_above) == (d(2), d(4))


def test_total_above_max_is_infeasible() -> None:
    result = allocate(bsb_algebra_9(), student(26))
    assert isinstance(result, Infeasible)
    assert (result.nearest_below, result.nearest_above) == (d(25), None)


def test_chsb_unreachable_rounded_total_reports_neighbours() -> None:
    small = Assessment(
        kind=AssessmentKind.CHSB,
        sum_mode=SumMode.ROUNDED,
        tasks=(Task.all_or_nothing("1", d(5), "M"), Task.all_or_nothing("2", d(5), "M")),
    )
    result = allocate(small, student(7))
    assert isinstance(result, Infeasible)
    assert (result.nearest_below, result.nearest_above) == (d(5), d(10))


def test_half_points() -> None:
    halves = Assessment(
        kind=AssessmentKind.BSB,
        sum_mode=SumMode.EXACT,
        tasks=tuple(
            Task(id=str(i), max_points=d(3), allowed_values=tuple(d(v) / 2 for v in range(7)))
            for i in (1, 2)
        ),
    )
    result = _ok(halves, allocate(halves, student("2.5")))
    assert _values(result) == ["1.5", "1"]


def test_known_values_are_kept_and_rest_is_filled() -> None:
    bsb = bsb_algebra_9()
    result = _ok(bsb, allocate(bsb, student(17, q4=6, q1=0)))
    assert result.values["4"] == 6
    assert result.values["1"] == 0
    assert sum(result.values.values()) == 17


def test_all_tasks_known() -> None:
    bsb = bsb_algebra_9()
    known = {"q1": 4, "q2": 5, "q3": 5, "q4": 6, "q5": 5}
    assert isinstance(allocate(bsb, student(25, **known)), Allocation)
    mismatch = allocate(bsb, student(24, **known))
    assert isinstance(mismatch, Infeasible)
    assert mismatch.reason is InfeasibleReason.TOTAL_UNREACHABLE


def test_only_one_task_free() -> None:
    bsb = bsb_algebra_9()
    result = _ok(bsb, allocate(bsb, student(20, q1=4, q2=5, q3=2, q4=6)))
    assert result.values["5"] == 3


def test_known_value_not_allowed() -> None:
    result = allocate(bsb_algebra_9(), student(17, q3=1))
    assert isinstance(result, Infeasible)
    assert result.reason is InfeasibleReason.INVALID_KNOWN_VALUE


def test_known_value_for_unknown_task() -> None:
    result = allocate(bsb_algebra_9(), student(17, q9=1))
    assert isinstance(result, Infeasible)
    assert result.reason is InfeasibleReason.INVALID_KNOWN_VALUE


@pytest.mark.parametrize("total", ["-1", "17.25"])
def test_invalid_totals(total: str) -> None:
    result = allocate(bsb_algebra_9(), student(total))
    assert isinstance(result, Infeasible)
    assert result.reason is InfeasibleReason.INVALID_TOTAL


def test_rounded_mode_needs_integer_total() -> None:
    result = allocate(chsb_physics_7(), student("27.8"))
    assert isinstance(result, Infeasible)
    assert result.reason is InfeasibleReason.INVALID_TOTAL


@pytest.mark.parametrize("status", [StudentStatus.ABSENT, StudentStatus.MISSING])
def test_students_without_total_are_never_allocated(status: StudentStatus) -> None:
    with pytest.raises(ValueError, match="status"):
        allocate(bsb_algebra_9(), Student(display_name="Student_1", status=status))


def test_rounding_rule_changes_feasible_totals() -> None:
    def build(rule: RoundingRule) -> Assessment:
        return Assessment(
            kind=AssessmentKind.CHSB,
            sum_mode=SumMode.ROUNDED,
            rounding=rule,
            tasks=(Task.all_or_nothing("1", d("2.5"), "Q"),),
        )

    assert isinstance(allocate(build(RoundingRule.HALF_UP), student(3)), Allocation)
    assert isinstance(allocate(build(RoundingRule.HALF_EVEN), student(2)), Allocation)
    assert isinstance(allocate(build(RoundingRule.HALF_EVEN), student(3)), Infeasible)


def test_result_is_deterministic() -> None:
    chsb = chsb_physics_7()
    assert allocate(chsb, student(31)) == allocate(chsb, student(31))
