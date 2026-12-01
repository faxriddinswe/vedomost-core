"""Turn rubric text into a draft assessment structure plus warnings.

Regex first; the agent adds an LLM fallback in Phase 5 and the
teacher always confirms. Labels recognised (case-insensitive, comma or dot):

* ``(B-2ball)``, ``(Q-2,4ball)``, ``(M-5 ball)``, Cyrillic Б/Қ/К/М → CHSB item with category
* ``(4 ball)`` → BSB question with a maximum

Questions are numbered by the nearest preceding marker ("9.", "9)", "9-savol").
Gaps in the numbering become tasks with no label (the CHSB Q10 case) and a
warning; we never guess what they are, only suggest.

ASSUMPTION (ADR-014): no real rubric file was parsed yet; patterns come from the
e-maktab rubric labels
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from vedomost.core.models import (
    MAX_TASKS,
    Assessment,
    AssessmentKind,
    SumMode,
    Task,
    is_tenth_multiple,
)
from vedomost.core.numbers import parse_score
from vedomost.core.readers.errors import ReaderError, ReaderErrorCode, check_size
from vedomost.core.readers.rubric_docx import docx_text, is_docx
from vedomost.core.readers.rubric_pdf import is_pdf, pdf_text

_FROZEN = ConfigDict(frozen=True, extra="forbid")

_NUM = r"(\d{1,3}(?:[.,]\d+)?)"
# Every whitespace run inside a pattern is bounded (`_WS`): an unbounded `\s*` next to another
# optional part backtracks quadratically on a long run of spaces (ReDoS). Real labels have at
# most a couple of spaces; `_ws_collapse` also squeezes longer runs before matching.
_WS = r"\s{0,6}"
_CATEGORY_LABEL = re.compile(
    rf"\({_WS}([BQMБҚКМ]){_WS}[-–—:]?{_WS}{_NUM}{_WS}(?:ball|балл|б|b)?\.?{_WS}\)", re.IGNORECASE
)
_POINTS_LABEL = re.compile(rf"\({_WS}{_NUM}{_WS}(?:ball|балл)\.?{_WS}\)", re.IGNORECASE)
_MARKER = re.compile(
    r"(?m)^[ \t]{0,12}(\d{1,2})[ \t]{0,6}"
    r"([.)]|-?[ \t]{0,6}(?:savol|topshiriq|masala|вопрос|задание))",
    re.IGNORECASE,
)
_STATED_TOTAL = re.compile(
    rf"(?:jami|umumiy|maksimal|max|итого|всего)\D{{0,25}}?{_NUM}{_WS}(?:ball|балл)", re.IGNORECASE
)
_SPACE_RUN = re.compile(r"[^\S\n]{7,}")
#: Rubrics are a page or two; anything beyond this is cut (the first questions come first).
MAX_RUBRIC_CHARS = 300_000
#: A rubric lists at most this many questions (matches `models.MAX_TASKS`).
MAX_RUBRIC_QUESTIONS = MAX_TASKS
_KIND_CHSB = re.compile(r"\b(chsb|чсб|choraklik)\b", re.IGNORECASE)
_KIND_BSB = re.compile(r"\b(bsb|бсб|bo'lim)\b", re.IGNORECASE)
_WATERMARK_LINE = re.compile(r"e-?maktab", re.IGNORECASE)
_ID_RUN = re.compile(r"[A-Za-z0-9-]{12,}")
_CATEGORY_MAP = {"Б": "B", "Қ": "Q", "К": "Q", "М": "M"}


class RubricWarningCode(StrEnum):
    """Things the teacher must confirm or fix."""

    NO_QUESTIONS = "no_questions"
    NO_LABEL = "no_label"  # question number seen (or skipped) without points/category
    NUMBER_GUESSED = "number_guessed"  # label without a question number before it
    MIXED_LABELS = "mixed_labels"  # some items categorised, some not
    TOTAL_MISMATCH = "total_mismatch"  # stated total != sum of maxima
    TOO_MANY_QUESTIONS = "too_many_questions"  # beyond MAX_RUBRIC_QUESTIONS
    ALLOWED_VALUES_ASSUMED = "allowed_values_assumed"  # BSB steps not in the text
    SUGGESTION = "suggestion"  # e.g. "Q10 would be Q (2.4) to reach 40"


class RubricWarning(BaseModel):
    """One warning; ``detail`` is English, the bot words it in Uzbek."""

    model_config = _FROZEN

    code: RubricWarningCode
    task_id: str | None = None
    detail: str = ""


class TaskDraft(BaseModel):
    """A question as read from the rubric; unknown parts are None."""

    model_config = _FROZEN

    id: str
    max_points: Decimal | None = None
    category: str | None = None


class RubricDraft(BaseModel):
    """Draft structure for the teacher to confirm (never used unconfirmed)."""

    model_config = _FROZEN

    kind: AssessmentKind | None
    tasks: tuple[TaskDraft, ...]
    stated_total: Decimal | None
    warnings: tuple[RubricWarning, ...]

    @property
    def total_max(self) -> Decimal:
        """Sum of known maxima."""
        return sum((t.max_points for t in self.tasks if t.max_points is not None), Decimal(0))

    @property
    def complete(self) -> bool:
        """Every task has a maximum (and a category for CHSB)."""
        return bool(self.tasks) and all(
            t.max_points is not None and (self.kind is not AssessmentKind.CHSB or t.category)
            for t in self.tasks
        )

    def to_assessment(self) -> Assessment:
        """Build the Assessment after the teacher confirmed/fixed the draft.

        CHSB items are all-or-nothing; BSB questions accept every integer (or
        every 0.5 step for half-point maxima) unless the teacher says otherwise.
        """
        chsb = self.kind is AssessmentKind.CHSB
        missing = [t.id for t in self.tasks if t.max_points is None or (chsb and not t.category)]
        if self.kind is None or not self.tasks or missing:
            raise ValueError(f"draft is incomplete; fix tasks: {', '.join(missing) or 'all'}")
        tasks = []
        for draft in self.tasks:
            if draft.max_points is None:  # pragma: no cover - excluded by the check above
                raise ValueError(f"task {draft.id} has no maximum")
            if self.kind is AssessmentKind.CHSB:
                tasks.append(Task.all_or_nothing(draft.id, draft.max_points, draft.category))
            else:
                tasks.append(
                    Task(
                        id=draft.id,
                        max_points=draft.max_points,
                        allowed_values=default_allowed_values(draft.max_points),
                    )
                )
        fractional = any(t.max_points != t.max_points.to_integral_value() for t in tasks)
        return Assessment(
            kind=self.kind,
            tasks=tuple(tasks),
            sum_mode=SumMode.ROUNDED if fractional else SumMode.EXACT,
        )


def default_allowed_values(max_points: Decimal) -> tuple[Decimal, ...]:
    """0..max in steps of 1, or 0.5 for half-point maxima, else {0, max}."""
    for step in (Decimal(1), Decimal("0.5")):
        if (max_points / step) == (max_points / step).to_integral_value():
            count = int(max_points / step)
            return tuple(step * i for i in range(count + 1))
    return (Decimal(0), max_points)


def _drop_id_runs(text: str) -> str:
    """Remove long mixed letter+digit tokens (watermark/document ids): one linear pass."""

    def keep_or_drop(match: re.Match[str]) -> str:
        token = match.group(0)
        has_digit = any(c.isdigit() for c in token)
        has_letter = any(c.isalpha() for c in token)
        return "" if has_digit and has_letter else token

    return _ID_RUN.sub(keep_or_drop, text)


def strip_watermark(text: str) -> str:
    """Drop e-maktab watermark lines and long ID tokens (never stored)."""
    lines = [line for line in text.splitlines() if not _WATERMARK_LINE.search(line)]
    return _drop_id_runs("\n".join(lines))


@dataclass(frozen=True)
class _Label:
    start: int
    end: int
    points: Decimal
    category: str | None


def _labels(text: str) -> list[_Label]:
    found: dict[int, _Label] = {}
    for match in _CATEGORY_LABEL.finditer(text):
        letter = match.group(1).upper()
        found[match.start()] = _Label(
            match.start(),
            match.end(),
            parse_score(match.group(2)),
            _CATEGORY_MAP.get(letter, letter),
        )
    for match in _POINTS_LABEL.finditer(text):
        found.setdefault(
            match.start(), _Label(match.start(), match.end(), parse_score(match.group(1)), None)
        )
    return [found[key] for key in sorted(found)]


def parse_rubric_text(text: str) -> RubricDraft:
    """Parse rubric text into a draft structure with warnings.

    Linear in the text length: the text is capped, whitespace runs are squeezed, every regex
    is free of nested quantifiers, and question markers are matched to labels with one
    forward cursor instead of rescanning the marker list for every label.
    """
    text = _SPACE_RUN.sub(" ", strip_watermark(text[:MAX_RUBRIC_CHARS]))
    # (position, number, style); style "." / ")" / "word". Once the first question
    # is numbered, only markers of the same style start questions, so step lists
    # like "1) ... 2) ..." inside a "1." question are not mistaken for questions.
    markers = [
        (m.start(), int(m.group(1)), m.group(2) if m.group(2) in ".)" else "word")
        for m in _MARKER.finditer(text)
    ]
    style: str | None = None
    warnings: list[RubricWarning] = []
    tasks: dict[int, TaskDraft] = {}
    last = 0
    previous_end = 0
    cursor = 0  # first marker not yet looked at since the last accepted label
    for label in _labels(text):
        # Markers in [previous_end, label.start) that could start a question. Markers seen
        # for an earlier skipped label failed the same test (last/style are unchanged since),
        # so only the new ones are examined: each marker is visited once overall.
        best: tuple[int, str] | None = None
        while cursor < len(markers) and markers[cursor][0] < label.start:
            pos, n, marker_style = markers[cursor]
            cursor += 1
            if pos >= previous_end and n > last and style in (None, marker_style):
                best = (n, marker_style)
        if best is not None:
            number, style = best
        elif label.category is not None or not tasks:
            number = last + 1
            warnings.append(
                RubricWarning(
                    code=RubricWarningCode.NUMBER_GUESSED,
                    task_id=str(number),
                    detail="label found without a question number before it",
                )
            )
        else:
            continue  # "(1 ball)" inside a question: a rubric step, not a new question
        if number > MAX_RUBRIC_QUESTIONS:
            warnings.append(
                RubricWarning(
                    code=RubricWarningCode.TOO_MANY_QUESTIONS,
                    detail=f"more than {MAX_RUBRIC_QUESTIONS} questions; the rest is ignored",
                )
            )
            break
        tasks[number] = TaskDraft(id=str(number), max_points=label.points, category=label.category)
        last = number
        previous_end = label.end
        while cursor < len(markers) and markers[cursor][0] < previous_end:
            cursor += 1
    trailing = [
        n for pos, n, kind in markers if pos >= previous_end and n > last and style in (None, kind)
    ]
    expected = last + 1
    for number in trailing:  # unlabeled questions after the last label, in sequence
        if number != expected or number > MAX_RUBRIC_QUESTIONS:
            break
        tasks[number] = TaskDraft(id=str(number))
        expected += 1

    for number in range(1, max(tasks, default=0) + 1):
        if number not in tasks:
            tasks[number] = TaskDraft(id=str(number))
    ordered = tuple(tasks[n] for n in sorted(tasks))
    for task in ordered:
        if task.max_points is None:
            warnings.append(
                RubricWarning(
                    code=RubricWarningCode.NO_LABEL,
                    task_id=task.id,
                    detail="question has no points/category label",
                )
            )

    categorised = [t for t in ordered if t.category]
    plain = [t for t in ordered if t.max_points is not None and not t.category]
    if categorised and plain:
        warnings.append(
            RubricWarning(
                code=RubricWarningCode.MIXED_LABELS,
                detail=f"{len(categorised)} items have a category, {len(plain)} do not",
            )
        )

    kind: AssessmentKind | None
    if categorised:
        kind = AssessmentKind.CHSB
    elif plain:
        kind = AssessmentKind.BSB
    elif _KIND_CHSB.search(text):
        kind = AssessmentKind.CHSB
    elif _KIND_BSB.search(text):
        kind = AssessmentKind.BSB
    else:
        kind = None

    stated_match = _STATED_TOTAL.search(text)
    stated = parse_score(stated_match.group(1)) if stated_match else None
    draft = RubricDraft(kind=kind, tasks=ordered, stated_total=stated, warnings=())
    total = draft.total_max
    if not ordered:
        warnings.append(
            RubricWarning(code=RubricWarningCode.NO_QUESTIONS, detail="no questions recognised")
        )
    if stated is not None and ordered and stated != total:
        warnings.append(
            RubricWarning(
                code=RubricWarningCode.TOTAL_MISMATCH,
                detail=f"stated total {stated} != sum of question maxima {total}",
            )
        )
        warnings.extend(_suggest(ordered, stated - total))
    if kind is AssessmentKind.BSB and plain:
        warnings.append(
            RubricWarning(
                code=RubricWarningCode.ALLOWED_VALUES_ASSUMED,
                detail="step scores not read; every value 0..max assumed — confirm impossible ones",
            )
        )
    return draft.model_copy(update={"warnings": tuple(warnings)})


def _suggest(tasks: tuple[TaskDraft, ...], gap: Decimal) -> list[RubricWarning]:
    """If exactly one question is unlabeled and one category fits the gap, say so."""
    unlabeled = [t for t in tasks if t.max_points is None]
    if len(unlabeled) != 1 or gap <= 0 or not is_tenth_multiple(gap):
        return []
    points: dict[str, set[Decimal]] = {}
    for task in tasks:
        if task.category and task.max_points is not None:
            points.setdefault(task.category, set()).add(task.max_points)
    fits = [c for c, values in points.items() if values == {gap}]
    if len(fits) == 1:
        detail = f"would be {fits[0]} ({gap}) to reach the stated total"
    elif not points:
        detail = f"would be worth {gap} to reach the stated total"
    else:
        return []
    return [
        RubricWarning(code=RubricWarningCode.SUGGESTION, task_id=unlabeled[0].id, detail=detail)
    ]


def rubric_text(data: bytes) -> str:
    """Text of a rubric file: PDF, DOCX or plain UTF-8 text."""
    check_size(data)
    if is_pdf(data):
        return pdf_text(data)
    if is_docx(data):
        return docx_text(data)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ReaderError(ReaderErrorCode.UNSUPPORTED, "not PDF, DOCX or UTF-8 text") from error


def parse_rubric(data: bytes) -> RubricDraft:
    """Read a rubric file and return the draft structure."""
    return parse_rubric_text(rubric_text(data))
