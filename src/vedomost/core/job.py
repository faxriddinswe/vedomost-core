"""End-to-end pipeline used by the CLI now and by the agent later:
students + structure -> allocation -> validation -> layout -> file bytes.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from vedomost.core.allocator import allocate
from vedomost.core.models import MAX_STUDENTS, Assessment, Infeasible, Student, StudentStatus
from vedomost.core.renderers import OutputFormat, render, render_many
from vedomost.core.renderers.layout import (
    SheetEntry,
    SheetHeader,
    SheetLayout,
    build_layout,
    file_stem,
)

_FROZEN = ConfigDict(frozen=True, extra="forbid")

#: Vedomosts in one multi-sheet file (a teacher has a handful of classes).
MAX_JOBS_PER_FILE = 30


class VedomostJob(BaseModel):
    """Everything needed to produce one vedomost."""

    model_config = _FROZEN

    assessment: Assessment
    header: SheetHeader
    students: tuple[Student, ...] = Field(min_length=1, max_length=MAX_STUDENTS)
    decimal_separator: Literal[",", "."] = ","


class RowProblem(BaseModel):
    """A row that blocks generation. ``row`` is 0-based; no names (log-safe)."""

    model_config = _FROZEN

    row: int
    missing_score: bool = False
    infeasible: Infeasible | None = None


class JobProblems(BaseModel):
    """Generation refused: the teacher must resolve these rows first."""

    model_config = _FROZEN

    rows: tuple[RowProblem, ...]


class GeneratedFile(BaseModel):
    """A rendered vedomost ready to send."""

    model_config = _FROZEN

    file_name: str
    mime_type: str
    content: bytes


def build_job_layout(job: VedomostJob) -> SheetLayout | JobProblems:
    """Allocate every student; return the layout or every blocking problem at once."""
    entries: list[SheetEntry] = []
    problems: list[RowProblem] = []
    for row, student in enumerate(job.students):
        if student.status is StudentStatus.ABSENT:
            entries.append(student)
        elif student.status is StudentStatus.MISSING:
            problems.append(RowProblem(row=row, missing_score=True))
        else:
            result = allocate(job.assessment, student)
            if isinstance(result, Infeasible):
                problems.append(RowProblem(row=row, infeasible=result))
            else:
                entries.append(result)
    if problems:
        return JobProblems(rows=tuple(problems))
    return build_layout(job.assessment, job.header, entries, job.decimal_separator)


def generate(job: VedomostJob, output_format: OutputFormat) -> GeneratedFile | JobProblems:
    """Produce the file in the requested format, or the problems that block it."""
    layout = build_job_layout(job)
    if isinstance(layout, JobProblems):
        return layout
    return GeneratedFile(
        file_name=f"{layout.file_stem}.{output_format.value}",
        mime_type=output_format.mime_type,
        content=render(layout, output_format),
    )


def generate_many(
    jobs: Sequence[VedomostJob], output_format: OutputFormat
) -> GeneratedFile | JobProblems:
    """Several vedomosts in ONE file (xlsx: one sheet each; docx/pdf: one page-group each).

    Returns the problems of the first job that cannot be built (nothing is rendered then).
    """
    if not jobs:
        raise ValueError("no vedomosts to generate")
    if len(jobs) > MAX_JOBS_PER_FILE:
        raise ValueError(f"at most {MAX_JOBS_PER_FILE} vedomosts per file")
    layouts: list[SheetLayout] = []
    for job in jobs:
        layout = build_job_layout(job)
        if isinstance(layout, JobProblems):
            return layout
        layouts.append(layout)
    if len(layouts) == 1:
        stem = layouts[0].file_stem
    else:
        names = "_".join(job.header.assessment_name for job in jobs)
        stem = file_stem(jobs[0].header.model_copy(update={"assessment_name": names}))
    return GeneratedFile(
        file_name=f"{stem}.{output_format.value}",
        mime_type=output_format.mime_type,
        content=render_many(layouts, output_format),
    )
