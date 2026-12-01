"""Domain models for assessments, students and allocation results.

All point values are ``Decimal`` with at most one decimal place (0.1 granularity).
Nothing here hard-codes question counts, maxima or categories: every structure is
data supplied by the rubric parser or the teacher (ADR-009).
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vedomost.core.numbers import Score

#: Allocator granularity: every value must be a multiple of 1 / UNITS_PER_POINT.
UNITS_PER_POINT = 10

#: Hard caps that bound the allocator (ADR-048). The solver is a dynamic program over
#: ``tasks x reachable sums x allowed values``; with these limits one allocation stays far
#: below a second (measured in tests/core/test_perf_allocator.py).
MAX_TASKS = 50
MAX_TASK_POINTS = 100
MAX_TOTAL_POINTS = 100
MAX_ALLOWED_VALUES = 101
MAX_NAME_CHARS = 300
#: Students per vedomost (a class has ~45); bounds the per-job allocation work.
MAX_STUDENTS = 120


def to_units(value: Decimal) -> int:
    """Convert points to integer units (0.1 points). Raise if finer than 0.1."""
    scaled = value * UNITS_PER_POINT
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{value} is not a multiple of 0.1")
    return int(scaled)


def from_units(units: int) -> Decimal:
    """Convert integer units back to normalized points (30 -> 3, 24 -> 2.4)."""
    return Decimal(units) / UNITS_PER_POINT


def is_tenth_multiple(value: Decimal) -> bool:
    """True if ``value`` has at most one decimal place."""
    scaled = value * UNITS_PER_POINT
    return scaled == scaled.to_integral_value()


class AssessmentKind(StrEnum):
    """Type of summative assessment."""

    BSB = "BSB"
    CHSB = "CHSB"


class SumMode(StrEnum):
    """How the given total relates to the sum of task values."""

    EXACT = "exact"  # sum of values == total
    ROUNDED = "rounded"  # round(sum of values) == total


class RoundingRule(StrEnum):
    """Rounding rule for the shown total (ADR-008)."""

    HALF_UP = "half_up"  # 27.5 -> 28
    HALF_EVEN = "half_even"  # 27.5 -> 28, 26.5 -> 26 (banker's rounding)

    def apply(self, value: Decimal) -> Decimal:
        """Round ``value`` to an integer using this rule."""
        mode = ROUND_HALF_UP if self is RoundingRule.HALF_UP else ROUND_HALF_EVEN
        return value.quantize(Decimal(1), rounding=mode)


class StudentStatus(StrEnum):
    """Whether a student has a usable total."""

    OK = "ok"
    ABSENT = "absent"  # "kelmadi"
    MISSING = "missing"  # no score in the source file


_FROZEN = ConfigDict(frozen=True, extra="forbid")

TaskId = Annotated[str, Field(min_length=1)]


class Task(BaseModel):
    """One question (BSB) or test item (CHSB) with its allowed point values."""

    model_config = _FROZEN

    id: TaskId
    max_points: Score
    allowed_values: tuple[Score, ...] = Field(max_length=MAX_ALLOWED_VALUES)
    category: str | None = None

    @field_validator("allowed_values", mode="after")
    @classmethod
    def _sort_and_dedupe(cls, values: tuple[Decimal, ...]) -> tuple[Decimal, ...]:
        if not values:
            raise ValueError("allowed_values must not be empty")
        unique = sorted(set(values))
        for value in unique:
            if value < 0:
                raise ValueError(f"allowed value {value} is negative")
            if not is_tenth_multiple(value):
                raise ValueError(f"allowed value {value} is finer than 0.1")
        return tuple(unique)

    @model_validator(mode="after")
    def _max_matches_allowed(self) -> Self:
        if self.max_points <= 0:
            raise ValueError(f"task {self.id}: max_points must be positive")
        if self.max_points > MAX_TASK_POINTS:
            raise ValueError(f"task {self.id}: max_points is above {MAX_TASK_POINTS}")
        if self.allowed_values[-1] != self.max_points:
            raise ValueError(
                f"task {self.id}: largest allowed value {self.allowed_values[-1]} "
                f"!= max_points {self.max_points}"
            )
        return self

    @classmethod
    def all_or_nothing(cls, task_id: str, points: Decimal, category: str | None = None) -> Task:
        """Test item that gives either 0 or full points."""
        return cls(
            id=task_id,
            max_points=points,
            allowed_values=(Decimal(0), points),
            category=category,
        )

    @classmethod
    def integer_range(cls, task_id: str, max_points: int, category: str | None = None) -> Task:
        """Open question that accepts every integer 0..max_points."""
        if not 0 < max_points <= MAX_TASK_POINTS:
            raise ValueError(f"max_points must be 1..{MAX_TASK_POINTS}")
        return cls(
            id=task_id,
            max_points=Decimal(max_points),
            allowed_values=tuple(Decimal(v) for v in range(max_points + 1)),
            category=category,
        )


class Assessment(BaseModel):
    """A BSB or CHSB with its task structure."""

    model_config = _FROZEN

    kind: AssessmentKind
    tasks: tuple[Task, ...] = Field(min_length=1, max_length=MAX_TASKS)
    sum_mode: SumMode
    rounding: RoundingRule = RoundingRule.HALF_UP
    number: int | None = None
    subject: str = ""
    class_name: str = ""

    @model_validator(mode="after")
    def _check_structure(self) -> Self:
        ids = [task.id for task in self.tasks]
        if len(ids) != len(set(ids)):
            raise ValueError("task ids must be unique")
        if self.total_max > MAX_TOTAL_POINTS:
            raise ValueError(f"the maxima add up to more than {MAX_TOTAL_POINTS} points")
        if self.kind is AssessmentKind.CHSB:
            unlabeled = [task.id for task in self.tasks if not task.category]
            if unlabeled:
                raise ValueError(f"CHSB tasks without a category: {', '.join(unlabeled)}")
        return self

    @property
    def total_max(self) -> Decimal:
        """Maximum possible total."""
        return sum((task.max_points for task in self.tasks), Decimal(0))

    @property
    def categories(self) -> tuple[str, ...]:
        """Categories in order of first appearance (e.g. ('B', 'Q', 'M'))."""
        seen: dict[str, None] = {}
        for task in self.tasks:
            if task.category:
                seen.setdefault(task.category, None)
        return tuple(seen)

    def task(self, task_id: str) -> Task:
        """Look up a task by id."""
        for task in self.tasks:
            if task.id == task_id:
                return task
        raise KeyError(task_id)


class Student(BaseModel):
    """One row of the class list. ``known`` holds teacher-entered real task scores."""

    model_config = _FROZEN

    display_name: str = Field(max_length=MAX_NAME_CHARS)
    total: Score | None = None
    known: Mapping[str, Score] = Field(default_factory=dict, max_length=MAX_TASKS)
    status: StudentStatus = StudentStatus.OK

    @model_validator(mode="after")
    def _status_matches_total(self) -> Self:
        if self.status is StudentStatus.OK and self.total is None:
            raise ValueError("a student with status OK needs a total")
        if self.status is not StudentStatus.OK and self.total is not None:
            raise ValueError(f"a student with status {self.status} must not have a total")
        return self


class Allocation(BaseModel):
    """Per-task values chosen for one student."""

    model_config = _FROZEN

    student: Student
    values: Mapping[str, Decimal]
    category_totals: Mapping[str, Decimal]
    true_total: Decimal
    shown_total: Decimal


class InfeasibleReason(StrEnum):
    """Why no allocation exists."""

    TOTAL_UNREACHABLE = "total_unreachable"
    INVALID_TOTAL = "invalid_total"
    INVALID_KNOWN_VALUE = "invalid_known_value"


class Infeasible(BaseModel):
    """Structured failure: never adjust a total silently, report it."""

    model_config = _FROZEN

    student: Student
    reason: InfeasibleReason
    detail: str
    nearest_below: Decimal | None = None
    nearest_above: Decimal | None = None
