"""Rubric text extraction and draft-structure parsing (synthetic rubrics)."""

from __future__ import annotations

import io
from decimal import Decimal

import pytest
from docx import Document
from pypdf import PdfReader, PdfWriter

from vedomost import synthetic
from vedomost.core.allocator import allocate
from vedomost.core.models import Allocation, AssessmentKind, Student, SumMode
from vedomost.core.readers import ReaderError, ReaderErrorCode, parse_rubric, parse_rubric_text
from vedomost.core.readers.rubric import (
    RubricWarningCode,
    TaskDraft,
    default_allowed_values,
    rubric_text,
    strip_watermark,
)
from vedomost.core.readers.rubric_docx import docx_text, is_docx
from vedomost.core.readers.rubric_pdf import pdf_text

d = Decimal


def codes(text: str) -> list[RubricWarningCode]:
    return [w.code for w in parse_rubric_text(text).warnings]


def test_chsb_pdf_structure_and_q10_warning() -> None:
    draft = parse_rubric(synthetic.rubric_chsb_pdf())
    assert draft.kind is AssessmentKind.CHSB
    assert draft.stated_total == d(40)
    assert [t.id for t in draft.tasks] == [str(i) for i in range(1, 16)]
    assert draft.tasks[0] == TaskDraft(id="1", max_points=d(2), category="B")
    assert draft.tasks[1] == TaskDraft(id="2", max_points=d("2.4"), category="Q")
    assert draft.tasks[9] == TaskDraft(id="10")
    assert not draft.complete
    warnings = {(w.code, w.task_id): w.detail for w in draft.warnings}
    assert (RubricWarningCode.NO_LABEL, "10") in warnings
    assert warnings[(RubricWarningCode.SUGGESTION, "10")] == (
        "would be Q (2.4) to reach the stated total"
    )
    assert any(code is RubricWarningCode.TOTAL_MISMATCH for code, _ in warnings)
    with pytest.raises(ValueError, match="fix tasks: 10"):
        draft.to_assessment()


def test_confirmed_chsb_reproduces_worked_example() -> None:
    draft = parse_rubric(synthetic.rubric_chsb_pdf())
    tasks = tuple(
        TaskDraft(id="10", max_points=d("2.4"), category="Q") if t.id == "10" else t
        for t in draft.tasks
    )
    assessment = draft.model_copy(update={"tasks": tasks}).to_assessment()
    assert assessment.total_max == d(40)
    assert assessment.sum_mode is SumMode.ROUNDED
    result = allocate(assessment, Student(display_name="Test", total=d(28)))
    assert isinstance(result, Allocation)
    assert dict(result.category_totals) == {"B": d(6), "Q": d("16.8"), "M": d(5)}


def test_bsb_docx_structure() -> None:
    draft = parse_rubric(synthetic.rubric_bsb_docx())
    assert draft.kind is AssessmentKind.BSB
    assert [t.max_points for t in draft.tasks] == [d(4), d(5), d(5), d(6), d(5)]
    assert draft.stated_total == draft.total_max == d(25)
    assert [w.code for w in draft.warnings] == [RubricWarningCode.ALLOWED_VALUES_ASSUMED]
    assessment = draft.to_assessment()
    assert assessment.sum_mode is SumMode.EXACT
    assert assessment.tasks[0].allowed_values == tuple(d(v) for v in range(5))
    result = allocate(assessment, Student(display_name="Test", total=d(17)))
    assert isinstance(result, Allocation)
    assert list(result.values.values()) == [d(3), d(4), d(3), d(4), d(3)]


def test_cyrillic_labels_and_savol_markers() -> None:
    text = "1-savol matn (Б-2б)\n2-савол\n2 savol matn (Қ – 2.4 балл)\n3-topshiriq (М: 5)"
    draft = parse_rubric_text(text)
    assert [(t.id, t.category, t.max_points) for t in draft.tasks] == [
        ("1", "B", d(2)),
        ("2", "Q", d("2.4")),
        ("3", "M", d(5)),
    ]


def test_rubric_steps_in_parentheses_are_not_questions() -> None:
    text = "1. Yeching (4 ball)\n  1) formula (1 ball)\n  2) javob (2 ball)\n2. Chizing (5 ball)"
    draft = parse_rubric_text(text)
    assert [(t.id, t.max_points) for t in draft.tasks] == [("1", d(4)), ("2", d(5))]


def test_label_without_number_is_guessed_and_warned() -> None:
    draft = parse_rubric_text("Savol (B-2ball)\nYana savol (Q-2,4ball)")
    assert [t.id for t in draft.tasks] == ["1", "2"]
    assert codes("Savol (B-2ball)") == [RubricWarningCode.NUMBER_GUESSED]


def test_points_label_without_number_first() -> None:
    draft = parse_rubric_text("Tenglama (4 ball)")
    assert draft.tasks == (TaskDraft(id="1", max_points=d(4)),)


def test_trailing_and_gap_unlabeled_questions() -> None:
    text = "1. a (B-2ball)\n3. c (B-2ball)\n4. d\n5. e\n7. g"
    draft = parse_rubric_text(text)
    assert [t.id for t in draft.tasks] == ["1", "2", "3", "4", "5"]
    unlabeled = [w.task_id for w in draft.warnings if w.code is RubricWarningCode.NO_LABEL]
    assert unlabeled == ["2", "4", "5"]


def test_mixed_labels_warning() -> None:
    assert RubricWarningCode.MIXED_LABELS in codes("1. a (B-2ball)\n2. b (4 ball)")


def test_kind_from_keyword_when_no_labels() -> None:
    assert parse_rubric_text("1-BSB\n1. Savol").kind is AssessmentKind.BSB
    assert parse_rubric_text("CHSB\n1. Savol").kind is AssessmentKind.CHSB
    assert parse_rubric_text("1. Savol").kind is None


def test_no_questions() -> None:
    draft = parse_rubric_text("Hech narsa yo'q")
    assert draft.tasks == ()
    assert codes("Hech narsa yo'q") == [RubricWarningCode.NO_QUESTIONS]
    with pytest.raises(ValueError, match="incomplete"):
        draft.to_assessment()


def test_suggestion_without_categories() -> None:
    text = "Jami 10 ball\n1. a (4 ball)\n2. b\n3. c (3 ball)"
    draft = parse_rubric_text(text)
    suggestion = [w for w in draft.warnings if w.code is RubricWarningCode.SUGGESTION]
    assert suggestion[0].task_id == "2"
    assert suggestion[0].detail == "would be worth 3 to reach the stated total"


def test_no_suggestion_when_ambiguous() -> None:
    text = "Jami 10 ball\n1. a (B-2ball)\n2. b (Q-2ball)\n3. c"
    assert RubricWarningCode.SUGGESTION not in codes(text)
    two_missing = "Jami 10 ball\n1. a (B-2ball)\n2. b\n3. c"
    assert RubricWarningCode.SUGGESTION not in codes(two_missing)


def test_watermark_is_stripped() -> None:
    text = "e-maktab.uz 12345\n1. Savol (4 ball) ID A1B2C3D4E5F6G7\nOddiy matn"
    cleaned = strip_watermark(text)
    assert "e-maktab" not in cleaned
    assert "A1B2C3D4E5F6G7" not in cleaned
    assert "Oddiy matn" in cleaned


def test_watermark_never_in_draft() -> None:
    dumped = parse_rubric(synthetic.rubric_chsb_pdf()).model_dump_json()
    assert "8F3A9C21D7E44B2A" not in dumped  # pragma: allowlist secret (fake watermark ID)


@pytest.mark.parametrize(
    ("maximum", "expected"),
    [
        ("4", ["0", "1", "2", "3", "4"]),
        ("2.5", ["0", "0.5", "1.0", "1.5", "2.0", "2.5"]),
        ("2.4", ["0", "2.4"]),
    ],
)
def test_default_allowed_values(maximum: str, expected: list[str]) -> None:
    assert default_allowed_values(d(maximum)) == tuple(d(v) for v in expected)


def test_half_point_bsb_question() -> None:
    assessment = parse_rubric_text("1. a (2,5 ball)\n2. b (3 ball)").to_assessment()
    assert assessment.sum_mode is SumMode.ROUNDED
    assert d("1.5") in assessment.tasks[0].allowed_values


def test_rubric_text_plain_utf8() -> None:
    assert rubric_text("﻿1. Savol (4 ball)".encode()) == "1. Savol (4 ball)"


def test_rubric_text_rejects_binary() -> None:
    with pytest.raises(ReaderError) as info:
        rubric_text(b"\xff\xfe\x00\x81binary")
    assert info.value.code is ReaderErrorCode.UNSUPPORTED


def test_encrypted_pdf() -> None:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(synthetic.rubric_chsb_pdf())))
    writer.encrypt("sir")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(ReaderError) as info:
        pdf_text(buffer.getvalue())
    assert info.value.code is ReaderErrorCode.ENCRYPTED


def test_broken_pdf() -> None:
    with pytest.raises(ReaderError) as info:
        pdf_text(b"%PDF-1.4 garbage")
    assert info.value.code is ReaderErrorCode.UNREADABLE


def test_too_many_pdf_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    from vedomost.core.readers import rubric_pdf

    monkeypatch.setattr(rubric_pdf, "MAX_PAGES", 0)
    with pytest.raises(ReaderError) as info:
        pdf_text(synthetic.rubric_chsb_pdf())
    assert info.value.code is ReaderErrorCode.TOO_LARGE


def test_docx_tables_are_read_in_order() -> None:
    document = Document()
    document.add_paragraph("Mezon")
    table = document.add_table(rows=2, cols=3)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Savol"
    table.cell(0, 2).text = "Ball"
    table.cell(1, 0).text = "1. Yeching"
    table.cell(1, 2).text = "(4 ball)"
    document.add_paragraph("Jami: 4 ball")
    buffer = io.BytesIO()
    document.save(buffer)
    text = docx_text(buffer.getvalue())
    assert text.splitlines() == ["Mezon", "Savol | Ball", "1. Yeching | (4 ball)", "Jami: 4 ball"]
    assert parse_rubric(buffer.getvalue()).tasks == (TaskDraft(id="1", max_points=d(4)),)


def test_docx_detection_and_broken_docx() -> None:
    assert is_docx(synthetic.rubric_bsb_docx())
    assert not is_docx(synthetic.emaktab_chsb_xlsx())
    assert not is_docx(b"plain")
    assert not is_docx(b"PK\x03\x04 broken")
    with pytest.raises(ReaderError) as info:
        docx_text(synthetic.emaktab_chsb_xlsx())
    assert info.value.code is ReaderErrorCode.UNREADABLE
