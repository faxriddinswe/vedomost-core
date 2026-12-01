"""Property-based tests for the allocator invariants (allocator-testing skill)."""

import itertools
from decimal import Decimal
from fractions import Fraction

from hypothesis import given, settings
from hypothesis import strategies as st

from vedomost.core.allocator import allocate
from vedomost.core.models import (
    Allocation,
    Assessment,
    AssessmentKind,
    Infeasible,
    RoundingRule,
    Student,
    SumMode,
    Task,
    from_units,
)
from vedomost.core.validation import validate_allocation

CATEGORIES = ("B", "Q", "M")


@st.composite
def tasks(draw: st.DrawFn, index: int, chsb: bool, small: bool) -> Task:
    """A task with a random allowed set that always contains its maximum."""
    step = draw(st.sampled_from([10, 5, 1] if not small else [10, 5]))
    max_steps = draw(st.integers(1, 3 if small else 8))
    grid = [step * k for k in range(max_steps + 1)]
    allowed_units = draw(st.lists(st.sampled_from(grid), max_size=2 if small else 6).map(set)) | {
        grid[-1]
    }
    if draw(st.booleans()):
        allowed_units.add(0)
    category = draw(st.sampled_from(CATEGORIES)) if chsb else None
    return Task(
        id=f"t{index}",
        max_points=from_units(grid[-1]),
        allowed_values=tuple(from_units(u) for u in allowed_units),
        category=category,
    )


@st.composite
def assessments(draw: st.DrawFn, small: bool = False) -> Assessment:
    chsb = draw(st.booleans())
    count = draw(st.integers(1, 4 if small else 12))
    return Assessment(
        kind=AssessmentKind.CHSB if chsb else AssessmentKind.BSB,
        sum_mode=draw(st.sampled_from(SumMode)),
        rounding=draw(st.sampled_from(RoundingRule)),
        tasks=tuple(draw(tasks(i, chsb, small)) for i in range(count)),
    )


def _shown(assessment: Assessment, true_total: Decimal) -> Decimal:
    if assessment.sum_mode is SumMode.ROUNDED:
        return assessment.rounding.apply(true_total)
    return true_total


@st.composite
def feasible_cases(draw: st.DrawFn, small: bool = False) -> tuple[Assessment, Student]:
    """Sample one allowed value per task, so the resulting total is always reachable."""
    assessment = draw(assessments(small))
    sample = {t.id: draw(st.sampled_from(t.allowed_values)) for t in assessment.tasks}
    known_ids = draw(st.sets(st.sampled_from([t.id for t in assessment.tasks])))
    total = _shown(assessment, sum(sample.values(), Decimal(0)))
    student = Student(
        display_name="Student_1",
        total=total,
        known={task_id: sample[task_id] for task_id in sorted(known_ids)},
    )
    return assessment, student


@settings(max_examples=300, deadline=None)
@given(feasible_cases())
def test_feasible_totals_always_produce_valid_allocations(
    case: tuple[Assessment, Student],
) -> None:
    assessment, student = case
    result = allocate(assessment, student)
    assert isinstance(result, Allocation)
    assert validate_allocation(assessment, result).ok
    assert result.shown_total == student.total
    for task_id, value in student.known.items():
        assert result.values[task_id] == value
    assert allocate(assessment, student) == result  # deterministic


def _group(assessment: Assessment, task: Task) -> str:
    if assessment.kind is AssessmentKind.CHSB and task.category:
        return task.category
    return task.id


def _objective(assessment: Assessment, student: Student, values: dict[str, Decimal]) -> Fraction:
    """Independent re-implementation of the objective with exact fractions."""
    assert student.total is not None
    free = [t for t in assessment.tasks if t.id not in student.known]
    remaining = Fraction(student.total) - sum(Fraction(v) for v in student.known.values())
    free_max = sum(Fraction(t.max_points) for t in free)
    if free_max == 0:
        return Fraction(0)
    groups: dict[str, list[Task]] = {}
    for task in free:
        groups.setdefault(_group(assessment, task), []).append(task)
    cost = Fraction(0)
    for members in groups.values():
        value = sum(Fraction(values[t.id]) for t in members)
        target = sum(Fraction(t.max_points) for t in members) * remaining / free_max
        cost += (value - target) ** 2
    return cost


def _all_valid(assessment: Assessment, student: Student) -> list[dict[str, Decimal]]:
    choices = [
        [student.known[t.id]] if t.id in student.known else list(t.allowed_values)
        for t in assessment.tasks
    ]
    found = []
    for combo in itertools.product(*choices):
        if _shown(assessment, sum(combo, Decimal(0))) == student.total:
            found.append({t.id: v for t, v in zip(assessment.tasks, combo, strict=True)})
    return found


@settings(max_examples=300, deadline=None)
@given(feasible_cases(small=True))
def test_allocation_is_optimal_versus_brute_force(case: tuple[Assessment, Student]) -> None:
    assessment, student = case
    result = allocate(assessment, student)
    assert isinstance(result, Allocation)
    best = min(_objective(assessment, student, v) for v in _all_valid(assessment, student))
    assert _objective(assessment, student, dict(result.values)) == best


@settings(max_examples=300, deadline=None)
@given(assessments(small=True), st.integers(0, 40))
def test_infeasible_totals_report_reachable_neighbours(assessment: Assessment, total: int) -> None:
    student = Student(display_name="Student_1", total=Decimal(total))
    reachable = {
        _shown(assessment, sum(combo, Decimal(0)))
        for combo in itertools.product(*(t.allowed_values for t in assessment.tasks))
    }
    result = allocate(assessment, student)
    if Decimal(total) in reachable:
        assert isinstance(result, Allocation)
        return
    assert isinstance(result, Infeasible)
    below = [r for r in reachable if r < total]
    above = [r for r in reachable if r > total]
    assert result.nearest_below == (max(below) if below else None)
    assert result.nearest_above == (min(above) if above else None)
