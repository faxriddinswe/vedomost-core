"""Pipeline tests: job -> problems or file."""

from decimal import Decimal

from tests.core.builders import bsb_algebra_9
from tests.core.renderers.conftest import HEADER
from vedomost.core.job import GeneratedFile, JobProblems, VedomostJob, generate
from vedomost.core.models import InfeasibleReason, Student, StudentStatus
from vedomost.core.renderers import OutputFormat


def _job(*students: Student) -> VedomostJob:
    return VedomostJob(assessment=bsb_algebra_9(), header=HEADER, students=students)


def test_generates_file_with_absent_student() -> None:
    job = _job(
        Student(display_name="Student_1", total=Decimal(17)),
        Student(display_name="Student_2", status=StudentStatus.ABSENT),
    )
    result = generate(job, OutputFormat.XLSX)
    assert isinstance(result, GeneratedFile)
    assert result.file_name == "vedomost_9B_Algebra_1-BSB.xlsx"
    assert result.content.startswith(b"PK")


def test_collects_every_blocking_row() -> None:
    job = _job(
        Student(display_name="Student_1", total=Decimal(17)),
        Student(display_name="Student_2", total=Decimal(26)),
        Student(display_name="Student_3", status=StudentStatus.MISSING),
    )
    result = generate(job, OutputFormat.PDF)
    assert isinstance(result, JobProblems)
    assert [p.row for p in result.rows] == [1, 2]
    first, second = result.rows
    assert first.infeasible is not None
    assert first.infeasible.reason is InfeasibleReason.TOTAL_UNREACHABLE
    assert second.missing_score


def test_job_json_accepts_comma_scores() -> None:
    job = VedomostJob.model_validate_json(
        _job(Student(display_name="Student_1", total=Decimal(17)))
        .model_dump_json()
        .replace('"17"', '"17,0"')
    )
    assert job.students[0].total == Decimal("17.0")


def _two_jobs() -> list[VedomostJob]:
    from tests.core.builders import chsb_physics_7

    bsb = _job(Student(display_name="Student_1", total=Decimal(17)))
    chsb = VedomostJob(
        assessment=chsb_physics_7(),
        header=HEADER.model_copy(update={"assessment_name": "CHSB", "subject": "Fizika"}),
        students=(Student(display_name="Student_1", total=Decimal(28)),),
    )
    return [bsb, chsb]


def test_many_in_one_xlsx_has_a_sheet_per_vedomost() -> None:
    import io

    from openpyxl import load_workbook

    from vedomost.core.job import generate_many

    result = generate_many(_two_jobs(), OutputFormat.XLSX)
    assert isinstance(result, GeneratedFile)
    assert result.file_name == "vedomost_9B_Algebra_1-BSB_CHSB.xlsx"
    workbook = load_workbook(io.BytesIO(result.content))
    assert workbook.sheetnames == ["1-BSB", "CHSB"]
    assert "1-BSB" in str(workbook["1-BSB"]["A1"].value)
    assert "CHSB" in str(workbook["CHSB"]["A1"].value)


def test_many_in_one_docx_and_pdf() -> None:
    import io

    from docx import Document
    from pypdf import PdfReader

    from vedomost.core.job import generate_many

    docx = generate_many(_two_jobs(), OutputFormat.DOCX)
    assert isinstance(docx, GeneratedFile)
    document = Document(io.BytesIO(docx.content))
    assert len(document.tables) == 2
    assert len(document.sections) == 2

    pdf = generate_many(_two_jobs(), OutputFormat.PDF)
    assert isinstance(pdf, GeneratedFile)
    pages = PdfReader(io.BytesIO(pdf.content)).pages
    assert len(pages) == 2
    assert "1-BSB" in (pages[0].extract_text() or "")
    assert "CHSB" in (pages[1].extract_text() or "")


def test_many_sheet_names_are_unique_and_excel_safe() -> None:
    import io

    from openpyxl import load_workbook

    from vedomost.core.job import generate_many

    jobs = _two_jobs()
    odd = jobs[0].header.model_copy(update={"assessment_name": "1/BSB: [x]" + "y" * 40})
    jobs = [
        jobs[0].model_copy(update={"header": odd}),
        jobs[0].model_copy(update={"header": odd}),
    ]
    result = generate_many(jobs, OutputFormat.XLSX)
    assert isinstance(result, GeneratedFile)
    names = load_workbook(io.BytesIO(result.content)).sheetnames
    assert len(set(n.lower() for n in names)) == 2
    assert all(len(n) <= 31 and not set("\\/*?:[]") & set(n) for n in names)


def test_many_reports_problems_and_single_job_keeps_its_name() -> None:
    from vedomost.core.job import generate_many

    bad = _job(Student(display_name="Student_1", total=Decimal(26)))
    assert isinstance(generate_many([bad], OutputFormat.XLSX), JobProblems)
    single = generate_many(_two_jobs()[:1], OutputFormat.DOCX)
    assert isinstance(single, GeneratedFile)
    assert single.file_name == "vedomost_9B_Algebra_1-BSB.docx"
