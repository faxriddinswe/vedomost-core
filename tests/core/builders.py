"""Shared test builders for the worked examples of the domain rules (fake names only)."""

from decimal import Decimal

from vedomost.core.models import Assessment, AssessmentKind, Student, SumMode, Task


def d(value: str | int) -> Decimal:
    """Short Decimal constructor."""
    return Decimal(value)


def bsb_algebra_9() -> Assessment:
    """9th grade Algebra BSB-1: maxes 4,5,5,6,5; question 3 cannot give 1 point."""
    return Assessment(
        kind=AssessmentKind.BSB,
        sum_mode=SumMode.EXACT,
        tasks=(
            Task.integer_range("1", 4),
            Task.integer_range("2", 5),
            Task(id="3", max_points=d(5), allowed_values=tuple(d(v) for v in (0, 2, 3, 4, 5))),
            Task.integer_range("4", 6),
            Task.integer_range("5", 5),
        ),
    )


CHSB_CATEGORIES = {1: "B", 4: "B", 6: "B", 8: "M", 15: "M"}
CHSB_POINTS = {"B": d(2), "Q": d("2.4"), "M": d(5)}


def chsb_physics_7() -> Assessment:
    """7th grade Physics CHSB-1: B 3x2, Q 10x2.4, M 2x5 = 40 (Q10 assumed Q)."""
    tasks = []
    for number in range(1, 16):
        category = CHSB_CATEGORIES.get(number, "Q")
        tasks.append(Task.all_or_nothing(str(number), CHSB_POINTS[category], category))
    return Assessment(kind=AssessmentKind.CHSB, sum_mode=SumMode.ROUNDED, tasks=tuple(tasks))


def student(total: str | int | None, **known: str | int) -> Student:
    """Student_1 with a total and optional known task values (keyword = task id)."""
    return Student(
        display_name="Student_1",
        total=None if total is None else d(total),
        known={key.removeprefix("q"): d(value) for key, value in known.items()},
    )
