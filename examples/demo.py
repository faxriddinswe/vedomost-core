"""Generate sample BSB/CHSB sheets (Excel, Word, PDF) from synthetic data.

Run:  uv run python examples/demo.py out/
All names are invented ("O'quvchi 01" ...); no real pupil data is involved.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from vedomost.core.job import JobProblems, VedomostJob, generate
from vedomost.core.models import (
    Assessment,
    AssessmentKind,
    Student,
    StudentStatus,
    SumMode,
    Task,
)
from vedomost.core.renderers import OutputFormat
from vedomost.core.renderers.layout import SheetHeader

D = Decimal

HEADER = {
    "school": "Namuna maktabi",
    "teacher": "F. Fanov",
    "deputy": "M. Rahbarov",
    "reviewer": "O. Tekshiruvchiyev",
}


def students(totals: Sequence[str | None]) -> tuple[Student, ...]:
    """None marks an absent pupil."""
    return tuple(
        Student(display_name=f"O'quvchi {i:02d}", total=D(t))
        if t is not None
        else Student(display_name=f"O'quvchi {i:02d}", status=StudentStatus.ABSENT)
        for i, t in enumerate(totals, start=1)
    )


def bsb_job() -> VedomostJob:
    """5 tasks (max 4+5+5+6+5 = 25); task 3 cannot score 1 point."""
    assessment = Assessment(
        kind=AssessmentKind.BSB,
        sum_mode=SumMode.EXACT,
        tasks=(
            Task.integer_range("1", 4),
            Task.integer_range("2", 5),
            Task(id="3", max_points=D(5), allowed_values=tuple(D(v) for v in (0, 2, 3, 4, 5))),
            Task.integer_range("4", 6),
            Task.integer_range("5", 5),
        ),
    )
    header = SheetHeader(
        subject="Algebra", grade="9", letter="B", assessment_name="1-BSB", **HEADER
    )
    return VedomostJob(
        assessment=assessment,
        header=header,
        students=students(["17", "25", "12", None, "21", "8", "19", "23", "15", "0", "14", "20"]),
    )


def main(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    job = bsb_job()
    for output_format in OutputFormat:
        result = generate(job, output_format)
        if isinstance(result, JobProblems):
            print(f"cannot generate {output_format}: {result.rows}", file=sys.stderr)  # noqa: T201
            return 1
        path = out_dir / result.file_name
        path.write_bytes(result.content)
        print(path)  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out")))
