"""Regression tests for live structured-output reliability and bounded repair."""

import json

import pytest

from app.analysis import AnalysisOutputError, analyze_documents
from app.chat import ChatOutputError, ChatService
from app.models import (
    AnalysisResponse,
    ChatRequest,
    Chunk,
    Document,
    DocumentType,
    Evidence,
    ScoredRequirement,
)
from app.prompts import (
    ANALYSIS_REPAIR_SYSTEM_PROMPT,
    ANALYSIS_SYSTEM_PROMPT,
    CHAT_REPAIR_SYSTEM_PROMPT,
    CHAT_SYSTEM_PROMPT,
    build_chat_prompt,
)
from app.providers import GenerationResult

RESUME_ID = "resume-1"
JOB_ID = "job-1"
CHUNK_ID = "resume-chunk-1"
JOB_CHUNK_ID = "job-chunk-1"
QUOTE = "Built services using AWS Lambda and S3."


class SequenceProvider:
    """Return predefined outputs in order and record every prompt."""

    def __init__(self, outputs: list[str]) -> None:
        self.outputs = list(outputs)
        self.calls: list[tuple[str, str, dict[str, object]]] = []

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        self.calls.append(
            (system_prompt, user_prompt, {"index": len(self.calls)})
        )
        text = self.outputs.pop(0)
        return GenerationResult(
            text=text,
            stop_reason="end_turn",
            input_tokens=100 + len(self.calls),
            output_tokens=20 + len(self.calls),
            latency_ms=500 + len(self.calls),
            request_id=f"request-{len(self.calls)}",
        )


def fixtures() -> tuple[ChatRequest, Document, Document, list[Evidence]]:
    analysis = AnalysisResponse(
        resume_id=RESUME_ID,
        job_id=JOB_ID,
        alignment_score=100,
        requirements=[
            ScoredRequirement(
                skill="AWS",
                normalized_skill="aws",
                importance="required",
                description="Required: AWS cloud experience.",
                classification="full",
                evidence=QUOTE,
                explanation="Direct professional evidence.",
                weight=1.0,
                evidence_source={
                    "document_id": RESUME_ID,
                    "filename": "resume.txt",
                    "page_number": None,
                    "section": "PROFESSIONAL EXPERIENCE",
                    "section_type": "professional_experience",
                    "chunk_id": CHUNK_ID,
                },
            )
        ],
        resume_recommendations=[],
        skills_to_develop=[],
        mode="ai",
    )
    request = ChatRequest(
        question="How does the candidate's AWS experience align with this job?",
        resume_id=RESUME_ID,
        job_id=JOB_ID,
        analysis=analysis,
    )
    resume = Document(
        id=RESUME_ID,
        owner_id="owner",
        filename="resume.txt",
        document_type=DocumentType.RESUME,
        content_type="text/plain",
        created_at="2026-01-01T00:00:00Z",
        chunks=[
            Chunk(
                id=CHUNK_ID,
                document_id=RESUME_ID,
                owner_id="owner",
                document_type=DocumentType.RESUME,
                text=f"Professional experience: {QUOTE}",
            )
        ],
    )
    job = Document(
        id=JOB_ID,
        owner_id="owner",
        filename="job.txt",
        document_type=DocumentType.JOB,
        content_type="text/plain",
        created_at="2026-01-01T00:00:00Z",
        chunks=[
            Chunk(
                id=JOB_CHUNK_ID,
                document_id=JOB_ID,
                owner_id="owner",
                document_type=DocumentType.JOB,
                text="Requirements: AWS cloud experience.",
            )
        ],
    )
    evidence = [
        Evidence(
            chunk_id=CHUNK_ID,
            document_id=RESUME_ID,
            filename=resume.filename,
            quote=resume.chunks[0].text,
            source=f"resume: chunk {CHUNK_ID}",
        ),
        Evidence(
            chunk_id=JOB_CHUNK_ID,
            document_id=JOB_ID,
            filename=job.filename,
            quote=job.chunks[0].text,
            source=f"job: chunk {JOB_CHUNK_ID}",
        ),
    ]
    return request, resume, job, evidence


def claim(chunk_ids: list[str], anchor: str = QUOTE) -> str:
    return json.dumps(
        {
            "insufficient_evidence": False,
            "claims": [
                {
                    "text": "The candidate has AWS experience.",
                    "source": "resume",
                    "anchor": anchor,
                    "source_chunk_ids": chunk_ids,
                }
            ],
        }
    )


def test_chat_prompt_omits_analysis_evidence_chunk_ids() -> None:
    request, resume, job, evidence = fixtures()

    prompt = json.loads(build_chat_prompt(request, resume, job, evidence))

    requirements = prompt["validated_analysis"]["requirements"]
    assert requirements
    assert all("evidence_source" not in item for item in requirements)
    # The only citable chunk IDs are the retrieved evidence IDs.
    assert {
        item["chunk_id"] for item in prompt["retrieved_evidence"]
    } == {CHUNK_ID, JOB_CHUNK_ID}
    assert "evidence_source" not in json.dumps(prompt["validated_analysis"])
    assert "Cite only chunk IDs that appear verbatim in retrieved_evidence" in (
        CHAT_SYSTEM_PROMPT
    )
    assert "metadata, not citable evidence" in CHAT_SYSTEM_PROMPT


def test_chat_repair_accepts_one_corrected_output() -> None:
    request, resume, job, evidence = fixtures()
    provider = SequenceProvider(
        [
            claim(["analysis-chunk-not-retrieved"]),
            claim([CHUNK_ID]),
        ]
    )

    answer = ChatService(provider, repair_enabled=True).answer(
        request, resume, job, evidence
    )

    assert len(provider.calls) == 2
    assert answer.text == "The candidate has AWS experience."
    assert answer.cited_chunk_ids == (CHUNK_ID,)
    assert answer.repair is not None
    assert answer.repair.accepted is True
    assert answer.repair.input_tokens == 102
    assert answer.repair.output_tokens == 22
    assert answer.repair.latency_ms == 502

    repair_system, repair_user, _ = provider.calls[1]
    assert repair_system == CHAT_REPAIR_SYSTEM_PROMPT
    repair_prompt = json.loads(repair_user)
    assert repair_prompt["repair_request"]["validation_error"] == (
        "Chat output referenced unavailable evidence."
    )
    assert repair_prompt["repair_request"]["allowed_source_chunk_ids"] == [
        CHUNK_ID,
        JOB_CHUNK_ID,
    ]
    assert "analysis-chunk-not-retrieved" in (
        repair_prompt["repair_request"]["previous_response"]
    )
    assert {
        item["chunk_id"] for item in repair_prompt["retrieved_evidence"]
    } == {CHUNK_ID, JOB_CHUNK_ID}


def test_chat_repair_is_limited_to_one_attempt() -> None:
    request, resume, job, evidence = fixtures()
    provider = SequenceProvider(
        [
            claim(["missing-1"]),
            claim(["missing-2"]),
        ]
    )

    with pytest.raises(
        ChatOutputError, match="one repair attempt"
    ):
        ChatService(provider, repair_enabled=True).answer(
            request, resume, job, evidence
        )

    assert len(provider.calls) == 2


def test_chat_repair_does_not_run_when_disabled() -> None:
    request, resume, job, evidence = fixtures()
    provider = SequenceProvider([claim(["missing-1"])])

    with pytest.raises(ChatOutputError, match="unavailable evidence"):
        ChatService(provider).answer(request, resume, job, evidence)

    assert len(provider.calls) == 1


def test_chat_repair_never_validates_the_original_rejection_loosely() -> None:
    request, resume, job, evidence = fixtures()
    # The repaired response paraphrases the anchor, so it must still fail.
    provider = SequenceProvider(
        [claim(["missing-1"]), claim([CHUNK_ID], anchor="AWS experience")]
    )

    with pytest.raises(ChatOutputError):
        ChatService(provider, repair_enabled=True).answer(
            request, resume, job, evidence
        )

    assert len(provider.calls) == 2


def valid_analysis_output() -> str:
    return json.dumps(
        {
            "requirements": [
                {
                    "skill": "Python",
                    "normalized_skill": "python",
                    "importance": "required",
                    "description": "Required: Python.",
                    "classification": "missing",
                    "evidence": None,
                    "explanation": "No supporting resume evidence was found.",
                }
            ],
            "resume_recommendations": [],
            "skills_to_develop": [],
        }
    )


def test_analysis_repairs_one_invalid_json_response() -> None:
    provider = SequenceProvider(['{"requirements":', valid_analysis_output()])

    result = analyze_documents(
        provider,
        "Professional experience: Built Python services.",
        "Required: Python.",
        RESUME_ID,
        JOB_ID,
        enable_repair=True,
    )

    assert len(provider.calls) == 2
    # Post-processing resolves the resume mention of Python, so the repaired
    # response is classified from the same evidence validation as a normal run.
    assert [(item.skill, item.classification) for item in result.requirements] == [
        ("Python", "partial")
    ]
    repair_system, repair_user, _ = provider.calls[1]
    assert repair_system == ANALYSIS_REPAIR_SYSTEM_PROMPT
    repair_prompt = json.loads(repair_user)
    assert repair_prompt["repair_reason"] == "incomplete_json"
    assert repair_prompt["original_request"]["job_description"] == "Required: Python."
    assert repair_prompt["original_request"]["resume"] == (
        "Professional experience: Built Python services."
    )


def test_analysis_repair_failure_still_fails_closed() -> None:
    provider = SequenceProvider(['{"requirements":', "not json at all"])

    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            provider,
            "Professional experience: Built Python services.",
            "Required: Python.",
            RESUME_ID,
            JOB_ID,
            enable_repair=True,
        )

    assert len(provider.calls) == 2


def test_analysis_repair_is_not_attempted_for_policy_failures() -> None:
    provider = SequenceProvider(
        [
            json.dumps(
                {
                    "requirements": [
                        {
                            "skill": "Kubernetes",
                            "normalized_skill": "kubernetes",
                            "importance": "required",
                            "description": "Required: Kubernetes.",
                            "classification": "missing",
                            "evidence": None,
                            "explanation": "No evidence.",
                        }
                    ],
                    "resume_recommendations": [],
                    "skills_to_develop": [],
                }
            )
        ]
    )

    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            provider,
            "Professional experience: Built Python services.",
            "Required: Python.",
            RESUME_ID,
            JOB_ID,
            enable_repair=True,
        )

    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == (
        "unsupported_job_requirement"
    )
    assert len(provider.calls) == 1


def test_analysis_repair_is_disabled_by_default() -> None:
    provider = SequenceProvider(['{"requirements":'])

    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            provider,
            "Professional experience: Built Python services.",
            "Required: Python.",
            RESUME_ID,
            JOB_ID,
        )

    assert len(provider.calls) == 1


def test_analysis_prompt_names_canonical_technologies() -> None:
    # Guards the model-instruction half of the benchmark naming fix.
    normalized = " ".join(ANALYSIS_SYSTEM_PROMPT.split())
    assert "AWS, Python, React" in normalized
    assert "AWS cloud experience" in normalized
    assert "AWS requirements need AWS or a named AWS service" in normalized


def test_chat_accepts_one_complete_markdown_json_fence() -> None:
    request, resume, job, evidence = fixtures()
    provider = SequenceProvider(["```json\n" + claim([CHUNK_ID]) + "\n```"])

    answer = ChatService(provider).answer(request, resume, job, evidence)

    assert answer.text == "The candidate has AWS experience."
    assert answer.cited_chunk_ids == (CHUNK_ID,)
    assert answer.repair is None


def test_chat_fenced_output_still_fails_invalid_citations() -> None:
    request, resume, job, evidence = fixtures()
    provider = SequenceProvider(
        ["```json\n" + claim(["not-in-evidence"]) + "\n```"]
    )

    with pytest.raises(ChatOutputError, match="unavailable evidence"):
        ChatService(provider).answer(request, resume, job, evidence)


def test_chat_repair_prompt_restates_the_exact_schema() -> None:
    # The live repair call returned claim/evidence/source_chunk_id keys and was
    # rejected as invalid_schema. The repair prompt must name the exact keys.
    normalized = " ".join(CHAT_REPAIR_SYSTEM_PROMPT.split())
    assert "text, source, anchor, and source_chunk_ids" in normalized
    assert "never rename" in normalized
    assert "no Markdown fence" in normalized
