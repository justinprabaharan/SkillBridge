import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.job_references import (
    format_job_label,
    ordered_jobs,
    parse_job_reference_ordinals,
)
from app.models import Document, DocumentType

CORPUS_PATH = Path(__file__).parent / "fixtures" / "job_reference_parity_corpus.json"
PARITY_CASES = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))["cases"]


def document(
    document_id: str,
    document_type: DocumentType,
    filename: str,
) -> Document:
    return Document(
        id=document_id,
        owner_id="owner",
        filename=filename,
        document_type=document_type,
        content_type="text/plain",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_ordered_jobs_preserves_catalog_order_and_ignores_resumes() -> None:
    documents = [
        document("r1", DocumentType.RESUME, "resume.txt"),
        document("j1", DocumentType.JOB, "first.txt"),
        document("j2", DocumentType.JOB, "second.txt"),
    ]
    jobs = ordered_jobs(documents)
    assert [job.id for job in jobs] == ["j1", "j2"]
    assert format_job_label(2, jobs[1]) == "Job #2 (second.txt)"


def test_parses_explicit_displayed_job_identifiers() -> None:
    assert parse_job_reference_ordinals(
        "How does my experience align with Job #2?"
    ) == (2,)
    assert parse_job_reference_ordinals("What does Job 2 require?") == (2,)
    assert parse_job_reference_ordinals("Compare with job number 2") == (2,)
    assert parse_job_reference_ordinals("What does the third job require?") == (3,)
    assert parse_job_reference_ordinals("Compare the 2nd job") == (2,)
    assert parse_job_reference_ordinals(
        "How does my experience align with the 2nd job?"
    ) == (2,)
    assert parse_job_reference_ordinals(
        "How does my experience align with job number 2?"
    ) == (2,)


def test_parses_multiple_references_deduplicated_and_sorted() -> None:
    assert parse_job_reference_ordinals(
        "Compare Job #2 with Job #1 and the second job"
    ) == (1, 2)
    assert parse_job_reference_ordinals("Compare Job #1 and #2.") == (1, 2)
    assert parse_job_reference_ordinals("Compare the first and second job.") == (1, 2)


def test_does_not_treat_vague_job_phrases_as_explicit_references() -> None:
    for question in (
        "Compare this with another uploaded job description.",
        "What does the other job require?",
        "Should I apply for a different role?",
        "Compare this job with the current job.",
    ):
        assert parse_job_reference_ordinals(question) == (), question


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("My first job taught me a lot.", ()),
        ("I left my job 2 years ago.", ()),
        ("My second job was at Acme.", ()),
        ("How should I prepare for a second job interview?", ()),
        ("How should I prepare for the second job interview?", ()),
    ],
)
def test_career_history_phrases_do_not_select_an_uploaded_job(
    question: str, expected: tuple[int, ...]
) -> None:
    assert parse_job_reference_ordinals(question) == expected


@pytest.mark.parametrize("case", PARITY_CASES, ids=lambda case: case["question"])
def test_shared_job_reference_parity_corpus(case: dict[str, object]) -> None:
    expected = case["expected"]
    assert isinstance(expected, list)
    assert parse_job_reference_ordinals(str(case["question"])) == tuple(expected)
