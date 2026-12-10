"""Deterministic source-aware retrieval completeness regressions."""

import json

import pytest

from app.chat import ChatOutputError, ChatService
from app.completeness import (
    QuestionFocus,
    SourceSearch,
    augment_retrieval,
    classify_question,
)
from app.models import (
    AnalysisResponse,
    ChatRequest,
    Chunk,
    Document,
    DocumentType,
    Evidence,
    ScoredRequirement,
)
from app.providers import GenerationResult


RESUME_ID = "resume-1"
JOB_ONE_ID = "job-1"
JOB_TWO_ID = "job-2"
RESUME_ANGULAR_ID = "resume-angular"
RESUME_PYTHON_ID = "resume-python"
JOB_ONE_ANGULAR_ID = "job-one-angular"
JOB_TWO_DOCKER_ID = "job-two-docker"
JOB_TWO_RELATED_ID = "job-two-related"


def make_chunk(
    chunk_id: str,
    document_id: str,
    document_type: DocumentType,
    text: str,
    sequence: int = 1,
) -> Chunk:
    return Chunk(
        id=chunk_id,
        document_id=document_id,
        owner_id="owner",
        document_type=document_type,
        text=text,
        chunk_sequence=sequence,
    )


def make_document(
    document_id: str,
    document_type: DocumentType,
    filename: str,
    *chunks: Chunk,
) -> Document:
    return Document(
        id=document_id,
        owner_id="owner",
        filename=filename,
        document_type=document_type,
        content_type="text/plain",
        created_at="2026-01-01T00:00:00Z",
        chunks=list(chunks),
    )


def resume_document() -> Document:
    return make_document(
        RESUME_ID,
        DocumentType.RESUME,
        "resume.txt",
        make_chunk(
            RESUME_ANGULAR_ID,
            RESUME_ID,
            DocumentType.RESUME,
            "Professional Experience\nBuilt Angular dashboards for logistics teams.",
        ),
        make_chunk(
            RESUME_PYTHON_ID,
            RESUME_ID,
            DocumentType.RESUME,
            "Professional Experience\nBuilt Python APIs.",
        ),
    )


def job_one() -> Document:
    return make_document(
        JOB_ONE_ID,
        DocumentType.JOB,
        "job-one.txt",
        make_chunk(
            JOB_ONE_ANGULAR_ID,
            JOB_ONE_ID,
            DocumentType.JOB,
            "Requirements\n- Angular 16\n- Kubernetes",
        ),
    )


def job_two() -> Document:
    return make_document(
        JOB_TWO_ID,
        DocumentType.JOB,
        "job-two.txt",
        make_chunk(
            JOB_TWO_DOCKER_ID,
            JOB_TWO_ID,
            DocumentType.JOB,
            "Requirements\n- Docker\n- Python APIs\n- PostgreSQL",
        ),
    )


def job_two_with_related_term() -> Document:
    return make_document(
        JOB_TWO_ID,
        DocumentType.JOB,
        "job-two.txt",
        make_chunk(
            JOB_TWO_RELATED_ID,
            JOB_TWO_ID,
            DocumentType.JOB,
            "Requirements\n- AngularJS\n- Docker",
        ),
    )


def analysis_for(resume: Document, job: Document) -> AnalysisResponse:
    return AnalysisResponse(
        resume_id=resume.id,
        job_id=job.id,
        alignment_score=None,
        requirements=[],
        resume_recommendations=[],
        skills_to_develop=[],
        mode="mock",
    )


def analysis_with_requirements(
    resume: Document, job: Document, *skills: str
) -> AnalysisResponse:
    return AnalysisResponse(
        resume_id=resume.id,
        job_id=job.id,
        alignment_score=None,
        requirements=[
            ScoredRequirement(
                skill=skill,
                normalized_skill=skill.casefold(),
                importance="required",
                description=f"Requires {skill}",
                classification="missing",
                evidence=None,
                explanation="No supporting resume evidence was found.",
                weight=1.0,
            )
            for skill in skills
        ],
        resume_recommendations=[],
        skills_to_develop=[],
        mode="mock",
    )


def request_for(question: str, resume: Document, job: Document) -> ChatRequest:
    return ChatRequest(
        question=question,
        resume_id=resume.id,
        job_id=job.id,
        analysis=analysis_for(resume, job),
    )


def evidence_for(document: Document, chunk: Chunk) -> Evidence:
    return Evidence(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        filename=document.filename,
        quote=chunk.text,
        source=f"{document.document_type.value}: chunk {chunk.id}",
    )


def claim(text: str, source: str, anchor: str, *chunk_ids: str) -> dict:
    return {
        "text": text,
        "source": source,
        "anchor": anchor,
        "source_chunk_ids": list(chunk_ids),
    }


def not_listed(text: str, term: str, *chunk_ids: str) -> dict:
    return {
        "text": text,
        "source": "job",
        "not_listed": term,
        "source_chunk_ids": list(chunk_ids),
    }


def chat_output(*claims: dict) -> str:
    return json.dumps({"insufficient_evidence": False, "claims": list(claims)})


class FixedProvider:
    def __init__(self, text: str) -> None:
        self.text = text
        self.user_prompt = ""

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        self.user_prompt = user_prompt
        return GenerationResult(self.text, stop_reason="end_turn")


def augment(
    question: str, resume: Document, job: Document, retrieved: tuple[Chunk, ...] = ()
) -> tuple[tuple[Chunk, ...], SourceSearch | None]:
    return augment_retrieval(
        question,
        analysis_for(resume, job),
        resume,
        job,
        retrieved,
        per_document_limit=3,
    )


def test_direct_job_question_with_experience_with_is_not_a_comparison() -> None:
    question = "Does this job require experience with Docker?"

    chunks, search = augment(question, resume_document(), job_two())

    assert classify_question(question) == QuestionFocus.JOB_REQUIREMENTS
    assert search is not None
    assert {item.document_type for item in search.documents} == {DocumentType.JOB}
    assert all(chunk.document_id == JOB_TWO_ID for chunk in chunks)


def test_job_two_without_angular_establishes_not_explicitly_listed() -> None:
    resume, job = resume_document(), job_two()
    question = "Does this job require Angular?"

    chunks, search = augment(question, resume, job)

    assert classify_question(question) == QuestionFocus.JOB_REQUIREMENTS
    assert search is not None
    job_search = next(item for item in search.documents if item.document_type == DocumentType.JOB)
    assert job_search.found_terms == ()
    assert job_search.missing_terms == ("angular",)
    assert {chunk.document_id for chunk in chunks} == {job.id}
    coverage_id = job_search.prompt_payload()["coverage_chunk_ids"][0]
    assert coverage_id in {chunk.id for chunk in chunks}

    provider = FixedProvider(
        chat_output(
            not_listed(
                "Angular is not explicitly listed in the job description.",
                "Angular",
                str(coverage_id),
            )
        )
    )
    evidence = [evidence_for(job, chunk) for chunk in chunks]

    answer = ChatService(provider).answer(
        request_for(question, resume, job), resume, job, evidence, search
    )

    assert answer.text == "Angular is not explicitly listed in the job description."
    assert answer.cited_chunk_ids == (str(coverage_id),)


def test_resume_angular_cannot_prove_a_job_two_requirement() -> None:
    resume, job = resume_document(), job_two()
    chunks, search = augment(
        "Does this job require Angular?", resume, job, retrieved=(resume.chunks[0],)
    )
    assert search is not None
    assert resume.id not in {chunk.document_id for chunk in chunks}
    evidence = [evidence_for(job, chunk) for chunk in chunks]
    evidence.append(evidence_for(resume, resume.chunks[0]))

    provider = FixedProvider(
        chat_output(claim("This job requires Angular.", "job", "Angular", RESUME_ANGULAR_ID))
    )

    with pytest.raises(ChatOutputError, match="document scope"):
        ChatService(provider).answer(
            request_for("Does this job require Angular?", resume, job),
            resume,
            job,
            evidence,
            search,
        )


def test_job_two_docker_requirement_retrieves_job_evidence() -> None:
    resume, job = resume_document(), job_two()
    question = "Does this job list Docker?"

    chunks, search = augment(question, resume, job)

    assert classify_question(question) == QuestionFocus.JOB_REQUIREMENTS
    assert search is not None
    job_search = next(item for item in search.documents if item.document_type == DocumentType.JOB)
    assert job_search.found_terms == ("docker",)
    assert any("Docker" in chunk.text for chunk in chunks)
    job_chunk = next(chunk for chunk in chunks if "Docker" in chunk.text)
    provider = FixedProvider(
        chat_output(claim("The job requires Docker.", "job", "Docker", job_chunk.id))
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(job, job_chunk)],
        search,
    )

    assert answer.text == "The job requires Docker."
    assert answer.cited_chunk_ids == (job_chunk.id,)


def test_candidate_experience_question_uses_resume_evidence() -> None:
    resume, job = resume_document(), job_two()
    question = "Does the candidate have Angular experience?"

    chunks, search = augment(question, resume, job, retrieved=job.chunks)

    assert classify_question(question) == QuestionFocus.CANDIDATE_EXPERIENCE
    assert search is not None
    assert {item.document_type for item in search.documents} == {DocumentType.RESUME}
    assert {chunk.document_id for chunk in chunks} == {resume.id}
    angular_chunk = next(chunk for chunk in chunks if "Angular" in chunk.text)
    provider = FixedProvider(
        chat_output(
            claim(
                "The candidate documents Angular experience.",
                "resume",
                "Angular dashboards",
                angular_chunk.id,
            )
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, angular_chunk)],
        search,
    )

    assert answer.text == "The candidate documents Angular experience."
    assert answer.cited_chunk_ids == (angular_chunk.id,)


def test_broad_job_question_still_gets_selected_job_evidence() -> None:
    resume, job = resume_document(), job_two()
    question = "What are the job requirements?"

    chunks, search = augment(question, resume, job)

    assert classify_question(question) == QuestionFocus.JOB_REQUIREMENTS
    assert search is not None
    assert search.terms == ()
    assert {chunk.document_id for chunk in chunks} == {job.id}
    job_search = next(item for item in search.documents if item.document_type == DocumentType.JOB)
    coverage_id = job_search.prompt_payload()["coverage_chunk_ids"][0]
    provider = FixedProvider(
        chat_output(claim("The job requires Docker.", "job", "Docker", str(coverage_id)))
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(job, chunk) for chunk in chunks],
        search,
    )

    assert answer.text == "The job requires Docker."
    assert answer.cited_chunk_ids == (str(coverage_id),)


def test_job_document_search_is_bounded_to_selected_chunks() -> None:
    resume = resume_document()
    job = make_document(
        JOB_TWO_ID,
        DocumentType.JOB,
        "job-big.txt",
        *[
            make_chunk(
                f"job-big-{index}",
                JOB_TWO_ID,
                DocumentType.JOB,
                f"Requirements\n- Python APIs\n- Item {index}",
                index,
            )
            for index in range(1, 11)
        ],
    )
    question = "Does this job require Python?"

    chunks, search = augment(question, resume, job)

    assert search is not None
    assert len(job.chunks) == 10
    assert len(chunks) <= 3
    assert {chunk.document_id for chunk in chunks} == {job.id}
    job_search = next(item for item in search.documents if item.document_type == DocumentType.JOB)
    coverage_ids = job_search.prompt_payload()["coverage_chunk_ids"]
    assert isinstance(coverage_ids, list)
    assert len(coverage_ids) <= 3
    assert set(coverage_ids) <= {chunk.id for chunk in chunks}


def test_broad_candidate_question_still_gets_selected_resume_evidence() -> None:
    resume, job = resume_document(), job_two()
    question = "What about the candidate?"

    chunks, search = augment(question, resume, job)

    assert classify_question(question) == QuestionFocus.CANDIDATE_EXPERIENCE
    assert search is not None
    assert search.terms == ()
    assert {chunk.document_id for chunk in chunks} == {resume.id}
    resume_search = next(
        item for item in search.documents if item.document_type == DocumentType.RESUME
    )
    coverage_id = resume_search.prompt_payload()["coverage_chunk_ids"][0]
    provider = FixedProvider(
        chat_output(
            claim(
                "The candidate documents Angular experience.",
                "resume",
                "Angular dashboards",
                str(coverage_id),
            )
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, chunk) for chunk in chunks],
        search,
    )

    assert answer.text == "The candidate documents Angular experience."
    assert answer.cited_chunk_ids == (str(coverage_id),)


def test_comparison_question_searches_both_sources_independently() -> None:
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."

    chunks, search = augment(question, resume, job)

    assert classify_question(question) == QuestionFocus.COMPARISON
    assert search is not None
    assert search.terms == ("angular", "docker")
    assert {item.document_type for item in search.documents} == {
        DocumentType.RESUME,
        DocumentType.JOB,
    }
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    assert "Angular" in resume_chunk.text and "Docker" in job_chunk.text
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            claim("The job requires Docker.", "job", "Docker", job_chunk.id),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    assert answer.cited_chunk_ids == (resume_chunk.id, job_chunk.id)


def test_comparison_scopes_each_source_to_its_requested_terms() -> None:
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."

    chunks, search = augment(question, resume, job)

    assert search is not None
    assert search.terms == ("angular", "docker")
    documents = {item.document_type: item for item in search.documents}
    assert documents[DocumentType.RESUME].terms == ("angular",)
    assert documents[DocumentType.RESUME].missing_terms == ()
    assert documents[DocumentType.JOB].terms == ("docker",)
    assert documents[DocumentType.JOB].missing_terms == ()
    assert {chunk.document_id for chunk in chunks} == {resume.id, job.id}


def test_comparison_keeps_a_candidate_skill_list_on_the_candidate_side() -> None:
    resume, job = resume_document(), job_two()
    question = (
        "Compare the candidate's Angular and TypeScript experience "
        "with the job's Docker requirement."
    )

    chunks, search = augment(question, resume, job)

    assert search is not None
    documents = {item.document_type: item for item in search.documents}
    assert documents[DocumentType.RESUME].terms == ("angular", "typescript")
    assert documents[DocumentType.JOB].terms == ("docker",)
    assert documents[DocumentType.JOB].missing_terms == ()
    assert {chunk.document_id for chunk in chunks} == {resume.id, job.id}


def test_comparison_does_not_expand_to_analysis_terms_when_skills_are_requested() -> None:
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    analysis = analysis_with_requirements(resume, job, "Python", "Docker")

    chunks, search = augment_retrieval(
        question,
        analysis,
        resume,
        job,
        (),
        per_document_limit=3,
    )

    assert search is not None
    assert search.terms == ("angular", "docker")
    assert {chunk.document_id for chunk in chunks} == {resume.id, job.id}


def test_generic_comparison_expands_analysis_terms_without_filler_terms() -> None:
    resume, job = resume_document(), job_one()
    question = (
        "Compare the candidate's actual skills against the selected job's "
        "actual requirements."
    )
    analysis = analysis_with_requirements(resume, job, "Angular", "Docker")

    chunks, search = augment_retrieval(
        question,
        analysis,
        resume,
        job,
        (),
        per_document_limit=3,
    )

    assert search is not None
    assert search.terms == ("angular", "docker")
    documents = {item.document_type: item for item in search.documents}
    assert documents[DocumentType.RESUME].terms == ("angular", "docker")
    assert documents[DocumentType.JOB].terms == ("angular", "docker")
    assert {chunk.document_id for chunk in chunks} == {resume.id, job.id}


def test_comparison_drops_extra_absence_claim_for_candidate_side_term() -> None:
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            claim("The job requires Docker.", "job", "Docker", job_chunk.id),
            not_listed(
                "Angular is not required by the job description.",
                "Angular",
                job_chunk.id,
            ),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    # The unrequested absence claim is never surfaced; the requested comparison
    # remains available and every returned claim is still fully validated.
    assert answer.text == (
        "The candidate documents Angular.\nThe job requires Docker."
    )
    assert answer.cited_chunk_ids == (resume_chunk.id, job_chunk.id)


def test_comparison_drops_prose_definitive_absence_claim() -> None:
    """Live regression: the model added "Angular is not required" to a comparison."""
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    assert next(
        item for item in search.documents if item.document_type == DocumentType.JOB
    ).missing_terms == ()
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            claim("The job requires Docker.", "job", "Docker", job_chunk.id),
            claim(
                "Angular is not required by the job description.",
                "job",
                "Docker",
                job_chunk.id,
            ),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    assert answer.text == (
        "The candidate documents Angular.\nThe job requires Docker."
    )
    assert answer.cited_chunk_ids == (resume_chunk.id, job_chunk.id)


def test_comparison_drops_broad_absence_wording() -> None:
    """Unrequested absence must be dropped even when phrased indirectly."""
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    phrases = (
        "Angular is missing from the job description.",
        "The job lacks Angular.",
        "Angular is not part of the job requirements.",
        "The job does not include Angular.",
        "The job makes no mention of Angular.",
        "Angular is not a requirement for this role.",
    )

    for phrase in phrases:
        provider = FixedProvider(
            chat_output(
                claim(
                    "The candidate documents Angular.",
                    "resume",
                    "Angular dashboards",
                    resume_chunk.id,
                ),
                claim("The job requires Docker.", "job", "Docker", job_chunk.id),
                claim(phrase, "job", "Docker", job_chunk.id),
            )
        )

        answer = ChatService(provider).answer(
            request_for(question, resume, job),
            resume,
            job,
            [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
            search,
        )

        assert phrase not in answer.text
        assert answer.text == (
            "The candidate documents Angular.\nThe job requires Docker."
        )


def test_generic_comparison_has_no_absence_scope_and_drops_expansion_absence() -> None:
    resume, job = resume_document(), job_one()
    question = (
        "Compare the candidate's actual skills against the selected job's "
        "actual requirements."
    )
    analysis = analysis_with_requirements(resume, job, "Angular", "Docker")
    chunks, search = augment_retrieval(
        question, analysis, resume, job, (), per_document_limit=3
    )
    assert search is not None
    assert search.absence_terms == ()
    assert search.job_absence_terms == frozenset({"docker"})
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            claim("The job requires Angular.", "job", "Angular 16", job_chunk.id),
            not_listed(
                "Docker is not explicitly listed in the job description.",
                "Docker",
                job_chunk.id,
            ),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    # Query expansion found Docker missing, but the user never asked about it.
    assert answer.text == (
        "The candidate documents Angular.\nThe job requires Angular."
    )


def test_comparison_drops_absence_claim_for_a_term_the_job_lists() -> None:
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Python experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Python.", "resume", "Python APIs", resume_chunk.id),
            not_listed(
                "Docker is not explicitly listed in the job description.",
                "Docker",
                job_chunk.id,
            ),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    # Docker is authoritative job evidence; the false absence is never surfaced.
    assert answer.text == "The candidate documents Python."
    assert answer.cited_chunk_ids == (resume_chunk.id,)


def test_comparison_with_only_unrequested_absence_claims_abstains() -> None:
    resume, job = resume_document(), job_two()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    provider = FixedProvider(
        chat_output(
            not_listed(
                "Angular is not required by the job description.",
                "Angular",
                job_chunk.id,
            )
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(job, job_chunk)],
        search,
    )

    assert answer.text == "The retrieved evidence does not support a reliable answer."
    assert answer.cited_chunk_ids == ()


def test_comparison_missing_job_side_requirement_can_be_explicitly_absent() -> None:
    resume, job = resume_document(), job_one()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    documents = {item.document_type: item for item in search.documents}
    assert documents[DocumentType.JOB].terms == ("docker",)
    assert documents[DocumentType.JOB].missing_terms == ("docker",)
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    coverage_id = documents[DocumentType.JOB].prompt_payload()["coverage_chunk_ids"][0]
    job_chunk = next(chunk for chunk in chunks if chunk.id == coverage_id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            not_listed(
                "Docker is not explicitly listed in the job description.",
                "Docker",
                job_chunk.id,
            ),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    assert "not explicitly listed" in answer.text
    assert answer.cited_chunk_ids == (resume_chunk.id, job_chunk.id)


def test_comparison_missing_job_side_requirement_rejects_definitive_wording() -> None:
    resume, job = resume_document(), job_one()
    question = "Compare the candidate's Angular experience with the job's Docker requirement."
    chunks, search = augment(question, resume, job)
    assert search is not None
    documents = {item.document_type: item for item in search.documents}
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    coverage_id = documents[DocumentType.JOB].prompt_payload()["coverage_chunk_ids"][0]
    job_chunk = next(chunk for chunk in chunks if chunk.id == coverage_id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            not_listed("Docker is not required by the job.", "Docker", job_chunk.id),
        )
    )

    with pytest.raises(ChatOutputError, match="not explicitly listed"):
        ChatService(provider).answer(
            request_for(question, resume, job),
            resume,
            job,
            [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
            search,
        )


def test_comparison_can_discuss_missing_requirement_when_question_asks() -> None:
    resume, job = resume_document(), job_two()
    question = (
        "Compare the candidate's Angular experience with the job's Docker requirement, "
        "and is Angular required?"
    )
    chunks, search = augment(question, resume, job)
    assert search is not None
    documents = {item.document_type: item for item in search.documents}
    assert documents[DocumentType.JOB].terms == ("angular", "docker")
    assert documents[DocumentType.JOB].missing_terms == ("angular",)
    resume_chunk = next(chunk for chunk in chunks if chunk.document_id == resume.id)
    job_chunk = next(chunk for chunk in chunks if chunk.document_id == job.id)
    provider = FixedProvider(
        chat_output(
            claim("The candidate documents Angular.", "resume", "Angular dashboards", resume_chunk.id),
            claim("The job requires Docker.", "job", "Docker", job_chunk.id),
            not_listed(
                "Angular is not explicitly listed in the job description.",
                "Angular",
                job_chunk.id,
            ),
        )
    )

    answer = ChatService(provider).answer(
        request_for(question, resume, job),
        resume,
        job,
        [evidence_for(resume, resume_chunk), evidence_for(job, job_chunk)],
        search,
    )

    assert "Angular is not explicitly listed" in answer.text


def test_job_two_question_never_uses_job_one_requirements() -> None:
    resume, second, first = resume_document(), job_two(), job_one()
    question = "Does this job require Docker?"

    chunks, search = augment(question, resume, second, retrieved=first.chunks)

    assert search is not None
    assert {chunk.document_id for chunk in chunks} <= {resume.id, second.id}
    assert JOB_ONE_ID not in {chunk.document_id for chunk in chunks}
    assert all("Angular" not in chunk.text for chunk in chunks)
    provider = FixedProvider(
        chat_output(claim("The job requires Angular.", "job", "Angular", JOB_ONE_ANGULAR_ID))
    )

    with pytest.raises(ChatOutputError, match="unavailable evidence"):
        ChatService(provider).answer(
            request_for(question, resume, second),
            resume,
            second,
            [evidence_for(second, chunk) for chunk in chunks],
            search,
        )


def test_related_term_is_not_treated_as_definitive_absence() -> None:
    resume, job = resume_document(), job_two_with_related_term()
    question = "Does this job require Angular?"

    chunks, search = augment(question, resume, job)

    assert search is not None
    job_search = next(item for item in search.documents if item.document_type == DocumentType.JOB)
    assert job_search.missing_terms == ("angular",)
    assert "angularjs" in job_search.related_terms
    coverage_id = job_search.prompt_payload()["coverage_chunk_ids"][0]
    evidence = [evidence_for(job, chunk) for chunk in chunks]

    accepted = FixedProvider(
        chat_output(
            not_listed(
                "Angular is not explicitly listed; the job mentions AngularJS instead.",
                "Angular",
                str(coverage_id),
            )
        )
    )
    answer = ChatService(accepted).answer(
        request_for(question, resume, job), resume, job, evidence, search
    )
    assert "not explicitly listed" in answer.text

    rejected = FixedProvider(
        chat_output(
            not_listed(
                "The job does not require Angular.",
                "Angular",
                str(coverage_id),
            )
        )
    )
    with pytest.raises(ChatOutputError, match="not explicitly listed"):
        ChatService(rejected).answer(
            request_for(question, resume, job), resume, job, evidence, search
        )


def test_absence_term_must_be_covered_by_the_job_search() -> None:
    resume, job = resume_document(), job_two()
    chunks, search = augment("Does this job require Angular?", resume, job)
    assert search is not None
    coverage_id = next(iter(search.documents)).prompt_payload()["coverage_chunk_ids"][0]
    provider = FixedProvider(
        chat_output(
            not_listed(
                "Kubernetes is not explicitly listed in the job description.",
                "Kubernetes",
                str(coverage_id),
            )
        )
    )

    with pytest.raises(ChatOutputError, match="not checked"):
        ChatService(provider).answer(
            request_for("Does this job require Angular?", resume, job),
            resume,
            job,
            [evidence_for(job, chunk) for chunk in chunks],
            search,
        )


def test_candidate_question_cannot_claim_job_absence() -> None:
    resume, job = resume_document(), job_two()
    question = "Does the candidate have Angular experience?"
    chunks, search = augment(question, resume, job)
    assert search is not None
    job_chunk = job.chunks[0]
    provider = FixedProvider(
        chat_output(
            not_listed(
                "Angular is not explicitly listed in the job description.",
                "Angular",
                job_chunk.id,
            )
        )
    )

    with pytest.raises(ChatOutputError, match="without job coverage"):
        ChatService(provider).answer(
            request_for(question, resume, job),
            resume,
            job,
            [*(evidence_for(resume, chunk) for chunk in chunks), evidence_for(job, job_chunk)],
            search,
        )


def test_candidate_question_without_resume_evidence_still_abstains() -> None:
    resume, job = resume_document(), job_two()
    question = "Does the candidate have quantum chemistry experience?"

    chunks, search = augment(question, resume, job)

    assert chunks == ()
    assert search is not None
    resume_search = search.documents[0]
    assert resume_search.document_type == DocumentType.RESUME
    assert resume_search.found_terms == ()
    provider = FixedProvider(json.dumps({"insufficient_evidence": True, "claims": []}))

    answer = ChatService(provider).answer(
        request_for(question, resume, job), resume, job, [], search
    )

    assert answer.text == "The retrieved evidence does not support a reliable answer."
    assert answer.cited_chunk_ids == ()


def test_numbered_job_label_and_list_numbers_are_not_skill_terms() -> None:
    """A "Job 2" label and a numbered list must not create coverage noise."""
    resume = resume_document()
    job = make_document(
        JOB_TWO_ID,
        DocumentType.JOB,
        "job-two.txt",
        make_chunk(
            JOB_TWO_DOCKER_ID,
            JOB_TWO_ID,
            DocumentType.JOB,
            "REQUIRED SKILLS\n1. Python\n2. Docker",
        ),
    )
    question = "Does Job 2 explicitly list Angular?"

    chunks, search = augment(question, resume, job)

    assert search is not None
    assert search.terms == ("angular",)
    assert search.absence_terms == ("angular",)
    job_search = next(
        item for item in search.documents if item.document_type == DocumentType.JOB
    )
    assert job_search.terms == ("angular",)
    assert job_search.found_terms == ()
    assert job_search.missing_terms == ("angular",)
    assert {chunk.document_id for chunk in chunks} == {job.id}


def test_comparison_naming_a_numbered_job_expands_validated_analysis_terms() -> None:
    resume, job = resume_document(), job_one()
    question = (
        "Compare the candidate's actual skills against Job 1's actual requirements."
    )
    analysis = analysis_with_requirements(resume, job, "Angular", "Kubernetes")

    chunks, search = augment_retrieval(
        question, analysis, resume, job, (), per_document_limit=3
    )

    assert search is not None
    assert search.terms == ("angular", "kubernetes")
    # Query expansion can never authorise an absence claim on its own.
    assert search.absence_terms == ()
    documents = {item.document_type: item for item in search.documents}
    assert documents[DocumentType.RESUME].terms == ("angular", "kubernetes")
    assert documents[DocumentType.JOB].terms == ("angular", "kubernetes")
    assert {chunk.document_id for chunk in chunks} == {resume.id, job.id}


def test_job_question_reports_only_the_checked_job_term() -> None:
    resume, job = resume_document(), job_two()
    question = "Is Docker required by this job?"

    chunks, search = augment(question, resume, job)

    assert search is not None
    assert search.terms == ("docker",)
    job_search = next(
        item for item in search.documents if item.document_type == DocumentType.JOB
    )
    assert job_search.terms == ("docker",)
    assert job_search.found_terms == ("docker",)
    assert {chunk.document_id for chunk in chunks} == {job.id}
