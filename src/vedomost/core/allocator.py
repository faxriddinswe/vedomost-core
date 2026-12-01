"""Constrained proportional score allocator (ADR-010).

Given a student's total, choose a value for every task such that

* every value is in the task's allowed set,
* teacher-entered (known) values are kept as they are,
* the sum matches the total (EXACT) or rounds to it (ROUNDED),
* the values shown on the sheet are as close as possible to proportional.

"Shown on the sheet" defines the objective: BSB sheets show every task, so each task
is compared with its proportional target; CHSB sheets show category subtotals, so each
category subtotal is compared with its target. Objective: sum of squared deviations.

All arithmetic is on integers (1 unit = 0.1 point). Costs are scaled by the free
maximum ``M`` so that targets ``max * R / M`` never need division:
``(v - max * R / M)^2 * M^2 == (v * M - max * R)^2``.

Complexity (ADR-048): the search is a dynamic program over ``tasks x reachable sums x
allowed values``. The caps in ``models`` (at most 50 tasks, 100 points per task, 100 points
in total, 101 allowed values per task) bound the sums to 1000 units and the work to a few
million cheap steps; the worst allowed structure is benchmarked in
``tests/core/test_perf_allocator.py`` and stays well under a second. Work is linear in the
number of tasks and in the number of students, never exponential.

Tie-break (deterministic): among equal costs, the lexicographically largest vector of
shown values in task/category order wins, i.e. earlier columns get the higher value.
Inside a category, earlier tasks get the higher value.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal

from vedomost.core.models import (
    Allocation,
    Assessment,
    AssessmentKind,
    Infeasible,
    InfeasibleReason,
    Student,
    StudentStatus,
    SumMode,
    Task,
    from_units,
    is_tenth_multiple,
    to_units,
)

# (cost, chosen options in item order)
_Entry = tuple[int, tuple[int, ...]]


def _better(candidate: _Entry, current: _Entry) -> bool:
    """Lower cost wins; on a tie the lexicographically larger vector wins."""
    return candidate[0] < current[0] or (candidate[0] == current[0] and candidate[1] > current[1])


def _search(
    options: Sequence[Sequence[int]], cost: Callable[[int, int], int], limit: int | None = None
) -> dict[int, _Entry]:
    """Best choice for every reachable sum.

    ``options[i]`` lists the values item ``i`` can take; ``cost(i, value)`` is the
    item's cost. Returns ``{sum: (total cost, chosen values)}``. Keeping only the best
    prefix per sum is exact for (cost, lexicographic) ordering, because two prefixes
    with the same sum share every possible suffix.

    With ``limit`` every sum above it is dropped. That is exact for the sums that remain
    (values are never negative, so a prefix above the limit cannot lead to a sum below it)
    and roughly halves the work when the target sits in the middle of the range.
    """
    states: dict[int, _Entry] = {0: (0, ())}
    for index, item_options in enumerate(options):
        following: dict[int, _Entry] = {}
        for subtotal, (spent, chosen) in states.items():
            for value in item_options:
                new_cost = spent + cost(index, value)
                key = subtotal + value
                if limit is not None and key > limit:
                    break  # option lists are sorted ascending
                current = following.get(key)
                if current is not None and new_cost > current[0]:
                    continue  # strictly worse: skip building the tuple (hot path)
                candidate = (new_cost, (*chosen, value))
                if current is None or _better(candidate, current):
                    following[key] = candidate
        states = following
    return states


def _task_costs(
    tasks: Sequence[Task], task_cost: Callable[[Task, int], int]
) -> Callable[[int, int], int]:
    def cost(index: int, value: int) -> int:
        return task_cost(tasks[index], value)

    return cost


def _group_key(assessment: Assessment, task: Task) -> str:
    """Which sheet column a task contributes to."""
    if assessment.kind is AssessmentKind.CHSB and task.category:
        return task.category
    return task.id


def _shown(assessment: Assessment, total_units: int) -> Decimal:
    true_total = from_units(total_units)
    if assessment.sum_mode is SumMode.ROUNDED:
        return assessment.rounding.apply(true_total)
    return true_total


def _infeasible(
    student: Student,
    reason: InfeasibleReason,
    detail: str,
    shown_values: set[Decimal] | None = None,
) -> Infeasible:
    below = above = None
    if shown_values and student.total is not None:
        lower = [v for v in shown_values if v < student.total]
        higher = [v for v in shown_values if v > student.total]
        below = max(lower) if lower else None
        above = min(higher) if higher else None
    return Infeasible(
        student=student,
        reason=reason,
        detail=detail,
        nearest_below=below,
        nearest_above=above,
    )


def _check_inputs(assessment: Assessment, student: Student) -> Infeasible | dict[str, int]:
    """Validate the total and known values; return known values in units."""
    total = student.total
    if total is None:  # pragma: no cover - guarded by allocate()
        raise ValueError("student has no total")
    if total < 0 or not is_tenth_multiple(total):
        return _infeasible(student, InfeasibleReason.INVALID_TOTAL, f"total {total} is invalid")
    if assessment.sum_mode is SumMode.ROUNDED and total != total.to_integral_value():
        return _infeasible(
            student, InfeasibleReason.INVALID_TOTAL, f"rounded mode needs an integer total: {total}"
        )
    known_units: dict[str, int] = {}
    for task_id, value in student.known.items():
        try:
            task = assessment.task(task_id)
        except KeyError:
            return _infeasible(
                student, InfeasibleReason.INVALID_KNOWN_VALUE, f"unknown task {task_id}"
            )
        if value not in task.allowed_values:
            return _infeasible(
                student,
                InfeasibleReason.INVALID_KNOWN_VALUE,
                f"task {task_id}: {value} is not an allowed value",
            )
        known_units[task_id] = to_units(value)
    return known_units


def allocate(assessment: Assessment, student: Student) -> Allocation | Infeasible:
    """Split ``student.total`` over the assessment's tasks.

    Raises ``ValueError`` for students without a total (absent / missing): those must
    be reported to the teacher, never allocated.
    """
    if student.status is not StudentStatus.OK or student.total is None:
        raise ValueError(f"cannot allocate a student with status {student.status}")

    checked = _check_inputs(assessment, student)
    if isinstance(checked, Infeasible):
        return checked
    known_units = checked
    known_sum = sum(known_units.values())

    free_tasks = [task for task in assessment.tasks if task.id not in known_units]
    remaining = to_units(student.total) - known_sum  # R
    free_max = sum(to_units(task.max_points) for task in free_tasks)  # M

    def task_cost(task: Task, value: int) -> int:
        return (value * free_max - to_units(task.max_points) * remaining) ** 2

    # Group free tasks by the sheet column they feed, in order of first appearance.
    groups: dict[str, list[Task]] = {}
    for task in free_tasks:
        groups.setdefault(_group_key(assessment, task), []).append(task)
    group_tasks = list(groups.values())

    group_max = [sum(to_units(task.max_points) for task in tasks) for tasks in group_tasks]

    def group_cost(index: int, subtotal: int) -> int:
        return (subtotal * free_max - group_max[index] * remaining) ** 2

    def solve(
        limit: int | None,
    ) -> tuple[list[dict[int, tuple[int, ...]]], dict[int, _Entry]]:
        """Inner search: best per-task split for every reachable group subtotal; outer
        search: best combination of group subtotals for every reachable total."""
        splits_per_group: list[dict[int, tuple[int, ...]]] = []
        for tasks in group_tasks:
            inner = _search(
                [[to_units(v) for v in task.allowed_values] for task in tasks],
                _task_costs(tasks, task_cost),
                limit,
            )
            splits_per_group.append({subtotal: chosen for subtotal, (_, chosen) in inner.items()})
        found = _search([sorted(splits) for splits in splits_per_group], group_cost, limit)
        return splits_per_group, found

    def feasible_of(found: dict[int, _Entry]) -> dict[int, _Entry]:
        return {
            subtotal: entry
            for subtotal, entry in found.items()
            if _shown(assessment, known_sum + subtotal) == student.total
        }

    # First pass: only sums that can still reach the target (cheap, exact for those sums).
    # Only an infeasible total needs the unpruned pass, to report the nearest feasible totals.
    reach = remaining + (5 if assessment.sum_mode is SumMode.ROUNDED else 0)
    group_splits, outer = solve(reach)
    feasible = feasible_of(outer)
    if not feasible:
        group_splits, outer = solve(None)
        feasible = feasible_of(outer)
    if not feasible:
        reachable = {_shown(assessment, known_sum + subtotal) for subtotal in outer}
        return _infeasible(
            student,
            InfeasibleReason.TOTAL_UNREACHABLE,
            f"no combination of allowed values gives {student.total}",
            reachable,
        )

    entries = iter(feasible.values())
    best = next(entries)
    for entry in entries:
        if _better(entry, best):
            best = entry
    _, chosen_group_sums = best

    values_units = dict(known_units)
    for tasks, splits, subtotal in zip(group_tasks, group_splits, chosen_group_sums, strict=True):
        for task, value in zip(tasks, splits[subtotal], strict=True):
            values_units[task.id] = value

    values = {task.id: from_units(values_units[task.id]) for task in assessment.tasks}
    category_totals = {
        category: sum(
            (values[task.id] for task in assessment.tasks if task.category == category),
            Decimal(0),
        )
        for category in assessment.categories
    }
    total_units = sum(values_units.values())
    return Allocation(
        student=student,
        values=values,
        category_totals=category_totals,
        true_total=from_units(total_units),
        shown_total=_shown(assessment, total_units),
    )
