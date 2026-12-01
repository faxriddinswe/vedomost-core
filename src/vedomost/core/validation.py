"""Independent checks run on every allocation before a sheet is sent.

This module does not trust the allocator: it re-derives every invariant from the
assessment and the student. A sheet with any issue must not be sent.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from vedomost.core.models import Allocation, Assessment, SumMode


class IssueCode(StrEnum):
    """Kinds of validation failures."""

    MISSING_TASK = "missing_task"
    UNKNOWN_TASK = "unknown_task"
    VALUE_NOT_ALLOWED = "value_not_allowed"
    VALUE_ABOVE_MAX = "value_above_max"
    KNOWN_VALUE_CHANGED = "known_value_changed"
    TRUE_TOTAL_MISMATCH = "true_total_mismatch"
    SHOWN_TOTAL_MISMATCH = "shown_total_mismatch"
    INPUT_TOTAL_MISMATCH = "input_total_mismatch"
    CATEGORY_TOTAL_MISMATCH = "category_total_mismatch"


class ValidationIssue(BaseModel):
    """One problem. ``row`` is the 0-based position in the sheet (no names: logs-safe)."""

    model_config = ConfigDict(frozen=True)

    code: IssueCode
    row: int | None = None
    task_id: str | None = None
    detail: str = ""


class ValidationReport(BaseModel):
    """Result of validating one allocation or a whole sheet."""

    model_config = ConfigDict(frozen=True)

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def ok(self) -> bool:
        """True when nothing is wrong."""
        return not self.issues


def _issues_for(
    assessment: Assessment, allocation: Allocation, row: int | None
) -> Iterable[ValidationIssue]:
    student = allocation.student
    task_ids = {task.id for task in assessment.tasks}

    for task_id in sorted(set(allocation.values) - task_ids):
        yield ValidationIssue(code=IssueCode.UNKNOWN_TASK, row=row, task_id=task_id)

    total = Decimal(0)
    for task in assessment.tasks:
        value = allocation.values.get(task.id)
        if value is None:
            yield ValidationIssue(code=IssueCode.MISSING_TASK, row=row, task_id=task.id)
            continue
        total += value
        if value > task.max_points:
            yield ValidationIssue(
                code=IssueCode.VALUE_ABOVE_MAX, row=row, task_id=task.id, detail=f"{value}"
            )
        if value not in task.allowed_values:
            yield ValidationIssue(
                code=IssueCode.VALUE_NOT_ALLOWED, row=row, task_id=task.id, detail=f"{value}"
            )
        known = student.known.get(task.id)
        if known is not None and known != value:
            yield ValidationIssue(
                code=IssueCode.KNOWN_VALUE_CHANGED,
                row=row,
                task_id=task.id,
                detail=f"{known} -> {value}",
            )

    if allocation.true_total != total:
        yield ValidationIssue(
            code=IssueCode.TRUE_TOTAL_MISMATCH,
            row=row,
            detail=f"{allocation.true_total} != {total}",
        )

    expected_shown = (
        assessment.rounding.apply(total) if assessment.sum_mode is SumMode.ROUNDED else total
    )
    if allocation.shown_total != expected_shown:
        yield ValidationIssue(
            code=IssueCode.SHOWN_TOTAL_MISMATCH,
            row=row,
            detail=f"{allocation.shown_total} != {expected_shown}",
        )
    if student.total != expected_shown:
        yield ValidationIssue(
            code=IssueCode.INPUT_TOTAL_MISMATCH,
            row=row,
            detail=f"{student.total} != {expected_shown}",
        )

    for category in assessment.categories:
        expected = sum(
            (
                allocation.values.get(task.id, Decimal(0))
                for task in assessment.tasks
                if task.category == category
            ),
            Decimal(0),
        )
        if allocation.category_totals.get(category) != expected:
            yield ValidationIssue(
                code=IssueCode.CATEGORY_TOTAL_MISMATCH,
                row=row,
                task_id=category,
                detail=f"{allocation.category_totals.get(category)} != {expected}",
            )


def validate_allocation(
    assessment: Assessment, allocation: Allocation, row: int | None = None
) -> ValidationReport:
    """Check one allocation against the assessment and the student's input."""
    return ValidationReport(issues=tuple(_issues_for(assessment, allocation, row)))


def validate_sheet(assessment: Assessment, allocations: Iterable[Allocation]) -> ValidationReport:
    """Check every row of a sheet; rows are numbered from 0 in the given order."""
    issues: list[ValidationIssue] = []
    for row, allocation in enumerate(allocations):
        issues.extend(_issues_for(assessment, allocation, row))
    return ValidationReport(issues=tuple(issues))
