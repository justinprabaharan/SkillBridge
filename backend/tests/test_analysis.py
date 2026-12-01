import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.main as api
from app.analysis import AnalysisOutputError, analyze_documents, select_evidence_excerpt
from app.config import Settings
from app.ingestion import chunk_text
from app.models import Chunk, DocumentType, ScoredRequirement
from app.providers import BedrockProvider, GenerationResult, LLMProvider, ProviderError
from app.scoring import calculate_alignment
from app.store import ChunkStore


def item(skill: str, importance: str, classification: str, evidence: str | None) -> dict:
    return {
        "skill": skill, "normalized_skill": skill.lower(), "importance": importance,
        "description": f"Job requires {skill}", "classification": classification,
        "evidence": evidence, "explanation": "Based on the supplied resume.",
    }


def response() -> dict:
    return {
        "requirements": [
            item("Python", "required", "full", "Built Python services"),
            item("SQL", "required", "partial", "SQL"),
            item("AWS", "preferred", "missing", None),
        ],
        "resume_recommendations": ["Explain the scope of SQL work if applicable."],
        "skills_to_develop": [{
            "skill": "AWS", "recommendation": "Practice deploying a service on AWS.",
            "rationale": "The job prefers AWS experience.",
        }],
    }


class StubProvider(LLMProvider):
    def __init__(
        self,
        text: str,
        *,
        stop_reason: str | None = None,
        content_block_types: tuple[tuple[str, ...], ...] = (),
    ) -> None:
        self.text = text
        self.stop_reason = stop_reason
        self.content_block_types = content_block_types
        self.prompts: list[tuple[str, str]] = []

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        self.prompts.append((system_prompt, user_prompt))
        return GenerationResult(
            self.text,
            stop_reason=self.stop_reason,
            content_block_types=self.content_block_types,
        )


def analyze(data: dict):
    return analyze_documents(
        StubProvider(json.dumps(data)), "Built Python services; SQL", "Python SQL AWS",
        "resume", "job",
    )


def referenced_response(
    *,
    document_id: str,
    chunk_id: str,
    start_offset: int,
    end_offset: int,
) -> dict:
    data = response()
    requirement = item("Python", "required", "full", None)
    requirement["evidence_reference"] = {
        "source_document_id": document_id,
        "chunk_id": chunk_id,
        "start_offset": start_offset,
        "end_offset": end_offset,
        "evidence_type": "direct",
    }
    data["requirements"] = [requirement]
    return data


def test_valid_analysis_and_weighted_score() -> None:
    result = analyze(response())
    assert result.alignment_score == 60.0
    assert [(r.classification, r.weight) for r in result.requirements] == [
        ("full", 2.0), ("partial", 2.0), ("missing", 1.0)
    ]
    assert result.requirements[0].evidence == "Built Python services"
    assert result.requirements[2].evidence is None
    assert result.skills_to_develop[0].skill == "AWS"


def test_extracts_json_from_fences_and_harmless_surrounding_text() -> None:
    payload = json.dumps(response())
    for text in (
        f"```json\n{payload}\n```",
        f"Analysis follows:\n{payload}",
        f"{payload}\nEnd of analysis.",
    ):
        result = analyze_documents(StubProvider(text), "Built Python services; SQL", "Python SQL AWS", "r", "j")
        assert result.alignment_score == 60.0


@pytest.mark.parametrize("classification,score", [("full", 100), ("partial", 50), ("missing", 0)])
def test_individual_classifications(classification: str, score: float) -> None:
    data = response()
    data["requirements"] = [
        item("Python", "required", classification, None if classification == "missing" else "Python")
    ]
    assert analyze(data).alignment_score == score


def test_missing_assessment_does_not_infer_candidate_inability() -> None:
    data = response()
    data["requirements"] = [
        item("Kubernetes", "required", "missing", None)
    ]

    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "No Kubernetes experience documented.",
        "Required: Kubernetes administration.",
        "r",
        "j",
    )

    assert result.requirements[0].classification == "missing"
    assert result.requirements[0].evidence is None
    assert result.alignment_score == 0


@pytest.mark.parametrize("bad_weight", [0, -1, float("inf"), float("nan")])
def test_invalid_weight_rejected(bad_weight: float) -> None:
    with pytest.raises(ValidationError):
        ScoredRequirement(**item("Python", "required", "full", "Python"), weight=bad_weight)


def test_scoring_rejects_invalid_policy_and_empty_list() -> None:
    requirement = ScoredRequirement(**item("Python", "required", "full", "Python"), weight=1)
    with pytest.raises(ValueError):
        calculate_alignment([requirement])
    with pytest.raises(ValueError):
        calculate_alignment([])
    invalid = requirement.model_copy(update={"classification": "unknown", "weight": 2})
    with pytest.raises(ValueError):
        calculate_alignment([invalid])
    invalid = requirement.model_copy(update={"weight": 0})
    with pytest.raises(ValueError):
        calculate_alignment([invalid])


@pytest.mark.parametrize(
    "change",
    ["duplicate", "empty", "classification", "evidence", "extra", "missing-evidence", "missing-field", "wrong-type"],
)
def test_invalid_structured_output_is_rejected(change: str) -> None:
    data = response()
    if change == "duplicate":
        data["requirements"].append(item(" PYTHON ", "preferred", "partial", "Python"))
    elif change == "empty":
        data["requirements"] = []
    elif change == "classification":
        data["requirements"][0]["classification"] = "strong"
    elif change == "evidence":
        data["requirements"][0]["evidence"] = "Invented project"
    elif change == "extra":
        data["score"] = 100
    elif change == "missing-field":
        del data["resume_recommendations"]
    elif change == "wrong-type":
        data["requirements"] = "Python"
    else:
        data["requirements"][0]["evidence"] = None
    with pytest.raises(AnalysisOutputError):
        analyze(data)


@pytest.mark.parametrize("text", ["not JSON", '{"requirements":['])
def test_invalid_and_truncated_json_are_rejected(text: str) -> None:
    with pytest.raises(AnalysisOutputError):
        analyze_documents(StubProvider(text), "Python", "Python", "r", "j")


def test_empty_response_is_rejected() -> None:
    with pytest.raises(AnalysisOutputError):
        analyze_documents(StubProvider(""), "Python", "Python", "r", "j")


def test_token_limit_stop_reason_is_rejected_even_for_complete_json() -> None:
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            StubProvider(json.dumps(response()), stop_reason="max_tokens"),
            "Built Python services; SQL",
            "Python SQL AWS",
            "r",
            "j",
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "token_limit_truncation"


def test_unexpected_content_blocks_are_rejected() -> None:
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            StubProvider(
                json.dumps(response()),
                content_block_types=(("text",), ("image",)),
            ),
            "Built Python services; SQL",
            "Python SQL AWS",
            "r",
            "j",
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "unexpected_content_blocks"


def test_invalid_evidence_reference_is_rejected() -> None:
    data = response()
    data["requirements"] = [item("Python", "required", "full", "Invented project")]
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze(data)
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "invalid_evidence"


def test_chunk_offsets_resolve_the_public_evidence_quote() -> None:
    data = response()
    data["requirements"] = [{
        "skill": "Python",
        "normalized_skill": "python",
        "importance": "required",
        "description": "Python services",
        "classification": "full",
        "evidence": None,
        "evidence_reference": {
            "source_document_id": "r",
            "chunk_id": "r-1",
            "start_offset": 6,
            "end_offset": 12,
            "evidence_type": "direct",
        },
        "explanation": "Python is demonstrated.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Built Python services",
        "Python",
        "r",
        "j",
    )
    assert result.requirements[0].evidence == "Python"


def test_evidence_reference_is_presented_as_a_complete_bullet() -> None:
    source = "- Built enterprise interfaces with Angular and TypeScript."
    data = referenced_response(
        document_id="r",
        chunk_id="r-1",
        start_offset=3,
        end_offset=source.index("Angular") + len("Angular"),
    )
    result = analyze_documents(
        StubProvider(json.dumps(data)), source, "Angular", "r", "j"
    )
    assert result.requirements[0].evidence == source


def test_evidence_offsets_inside_words_expand_to_the_source_sentence() -> None:
    source = "Built Angular components for the dashboard."
    start = source.index("Angular") + 2
    end = source.index("components") + 4

    assert select_evidence_excerpt(source, start, end) == source


@pytest.mark.parametrize(
    ("resume", "expected"),
    [
        ("Worked with Angular versions 12 through 19.", "full"),
        ("Worked with Angular versions 12 through 15.", "partial"),
        ("Worked with Angular.", "partial"),
        ("Worked with Angular 17.", "full"),
    ],
)
def test_versioned_requirements_are_compared_deterministically(
    resume: str, expected: str
) -> None:
    data = response()
    data["requirements"] = [{
        "skill": "Angular",
        "normalized_skill": "angular",
        "importance": "required",
        "description": "Angular 16 or later",
        "classification": "partial",
        "evidence": resume,
        "explanation": "Angular evidence.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)), resume, "Angular 16 or later", "r", "j"
    )
    assert result.requirements[0].classification == expected


@pytest.mark.parametrize(
    ("resume", "expected"),
    [
        ("Built services using AWS Lambda and S3.", "full"),
        ("Built a personal project using Amazon Bedrock.", "partial"),
        ("Integrated a generic generative AI API.", "missing"),
        ("Built a service using a non-AWS cloud provider.", "missing"),
        ("Technical Skills: AWS", "partial"),
    ],
)
def test_aws_evidence_requires_provider_specific_experience(
    resume: str, expected: str
) -> None:
    data = response()
    data["requirements"] = [{
        "skill": "AWS",
        "normalized_skill": "aws",
        "importance": "required",
        "description": "AWS cloud experience",
        "classification": "full",
        "evidence": resume,
        "explanation": "AWS evidence.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)), resume, "AWS cloud experience", "r", "j"
    )
    assert result.requirements[0].classification == expected
    assert result.requirements[0].evidence == (
        None if expected == "missing" else resume
    )


def test_skills_only_and_personal_project_evidence_is_not_professional_full() -> None:
    data = response()
    data["requirements"] = [
        {
            "skill": "React",
            "normalized_skill": "react",
            "importance": "required",
            "description": "React development",
            "classification": "full",
            "evidence": "Technical Skills: React",
            "explanation": "React evidence.",
        },
        {
            "skill": "FastAPI",
            "normalized_skill": "fastapi",
            "importance": "required",
            "description": "FastAPI backend development",
            "classification": "full",
            "evidence": "Built a personal project using FastAPI.",
            "explanation": "FastAPI evidence.",
        },
    ]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Technical Skills: React\nBuilt a personal project using FastAPI.",
        "React and FastAPI backend development",
        "r",
        "j",
    )
    assert [item.classification for item in result.requirements] == ["partial", "partial"]


def test_recommendations_are_deduplicated_and_full_skills_are_not_development_gaps() -> None:
    data = response()
    data["requirements"] = [
        item("Python", "required", "full", "Built Python services"),
        item("AWS", "preferred", "partial", "SQL"),
    ]
    data["resume_recommendations"] = [
        "Add Python scope.",
        "Add Python scope.",
        "Clarify AWS scope.",
    ]
    data["skills_to_develop"] = [
        {"skill": "Python", "recommendation": "Learn Python.", "rationale": "Python"},
        {"skill": "AWS", "recommendation": "Practice AWS.", "rationale": "AWS"},
        {"skill": "AWS", "recommendation": "Practice AWS more.", "rationale": "AWS"},
    ]
    result = analyze(data)
    assert result.resume_recommendations == ["Add Python scope.", "Clarify AWS scope."]
    assert [item.skill for item in result.skills_to_develop] == ["AWS"]


@pytest.mark.parametrize("line_ending", ["\n", "\r\n"])
def test_evidence_offsets_resolve_against_exact_lf_and_crlf_chunk_text(
    line_ending: str,
) -> None:
    source = f"Built services{line_ending}Python engineer"
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    start = chunk.text.index("Python")
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=start,
        end_offset=start + len("Python engineer"),
    )
    provider = StubProvider(json.dumps(data))

    result = analyze_documents(
        provider,
        chunk.text,
        "Python",
        "r",
        "j",
        evidence_chunks=chunks,
        evidence_owner_id="owner",
    )

    prompt = json.loads(provider.prompts[0][1])
    assert prompt["resume_chunks"][0]["text"] == source
    assert result.requirements[0].evidence == "Python engineer"


def test_unicode_offsets_use_the_canonical_python_string_coordinates() -> None:
    source = "Built 🧑🏽‍💻 tools for résumé services"
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    quote = "🧑🏽‍💻"
    start = chunk.text.index(quote)
    provider = StubProvider(json.dumps(referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=start,
        end_offset=start + len(quote),
    )))

    result = analyze_documents(
        provider,
        chunk.text,
        "Python",
        "r",
        "j",
        evidence_chunks=chunks,
        evidence_owner_id="owner",
    )

    assert result.requirements[0].evidence == quote
    assert json.loads(provider.prompts[0][1])["resume_chunks"][0]["text"] == source


def test_duplicate_passages_are_addressed_by_distinct_chunk_ids() -> None:
    chunks = chunk_text(
        [(1, "Python engineer"), (2, "Python engineer")],
        "r",
        DocumentType.RESUME,
        owner_id="owner",
    )
    data = referenced_response(
        document_id="r",
        chunk_id=chunks[1].id,
        start_offset=0,
        end_offset=len("Python"),
    )
    provider = StubProvider(json.dumps(data))

    result = analyze_documents(
        provider,
        "\n".join(chunk.text for chunk in chunks),
        "Python",
        "r",
        "j",
        evidence_chunks=chunks,
        evidence_owner_id="owner",
    )

    prompt = json.loads(provider.prompts[0][1])
    assert prompt["resume_chunks"][0]["text"] == prompt["resume_chunks"][1]["text"]
    assert prompt["resume_chunks"][0]["chunk_id"] != prompt["resume_chunks"][1]["chunk_id"]
    assert result.requirements[0].evidence == "Python"


def test_overlap_passage_can_be_resolved_from_the_referenced_chunk() -> None:
    chunks = chunk_text(
        [(None, "abcdefghijklmnopqr")],
        "r",
        DocumentType.RESUME,
        owner_id="owner",
        chunk_size=8,
        overlap=3,
    )
    data = referenced_response(
        document_id="r",
        chunk_id=chunks[1].id,
        start_offset=0,
        end_offset=3,
    )

    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "\n".join(chunk.text for chunk in chunks),
        "Python",
        "r",
        "j",
        evidence_chunks=chunks,
        evidence_owner_id="owner",
    )

    assert result.requirements[0].evidence == "fgh"


def test_repeated_analysis_rechecks_the_same_canonical_source() -> None:
    chunks = chunk_text(
        [(None, "Python engineer")],
        "r",
        DocumentType.RESUME,
        owner_id="owner",
    )
    data = referenced_response(
        document_id="r",
        chunk_id=chunks[0].id,
        start_offset=0,
        end_offset=len("Python"),
    )
    provider = StubProvider(json.dumps(data))

    first = analyze_documents(
        provider, chunks[0].text, "Python", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )
    second = analyze_documents(
        provider, chunks[0].text, "Python", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    assert first.model_dump() == second.model_dump()
    assert first.requirements[0].evidence == second.requirements[0].evidence == "Python"
    assert provider.prompts[0] == provider.prompts[1]


def test_legacy_quote_only_evidence_remains_supported_for_selected_chunks() -> None:
    data = response()
    data["requirements"] = [item("Python", "required", "full", "Python")]

    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Python engineer",
        "Python",
        "r",
        "j",
        evidence_chunks=chunk_text(
            [(None, "Python engineer")],
            "r",
            DocumentType.RESUME,
            owner_id="owner",
        ),
        evidence_owner_id="owner",
    )

    assert result.requirements[0].evidence == "Python"


@pytest.mark.parametrize(
    "chunk",
    [
        Chunk(
            id="other-1",
            document_id="other",
            owner_id="owner",
            document_type=DocumentType.RESUME,
            text="Private other resume",
        ),
        Chunk(
            id="r-1",
            document_id="r",
            owner_id="other-owner",
            document_type=DocumentType.RESUME,
            text="Private other owner",
        ),
        Chunk(
            id="r-1",
            document_id="r",
            owner_id="owner",
            document_type=DocumentType.JOB,
            text="Private job document",
        ),
    ],
)
def test_invalid_source_chunks_are_rejected_before_provider_call(chunk: Chunk) -> None:
    provider = StubProvider(json.dumps(response()))

    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            provider,
            "Python",
            "Python",
            "r",
            "j",
            evidence_chunks=[chunk],
            evidence_owner_id="owner",
        )

    assert provider.prompts == []


def test_empty_explicit_source_chunks_are_rejected() -> None:
    provider = StubProvider(json.dumps(response()))

    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            provider, "Python", "Python", "r", "j", evidence_chunks=[]
        )

    assert provider.prompts == []


def test_duplicate_explicit_chunk_ids_are_rejected() -> None:
    chunk = chunk_text(
        [(None, "Python engineer")],
        "r",
        DocumentType.RESUME,
        owner_id="owner",
    )[0]
    duplicate = chunk.model_copy(update={"text": "Other source text"})
    provider = StubProvider(json.dumps(response()))

    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            provider,
            "Python",
            "Python",
            "r",
            "j",
            evidence_chunks=[chunk, duplicate],
            evidence_owner_id="owner",
        )

    assert provider.prompts == []


@pytest.mark.parametrize(
    "reference",
    [
        {"source_document_id": "other", "chunk_id": "r-1", "start_offset": 0, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": "unknown", "start_offset": 0, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": None, "start_offset": 0, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": "r-1", "start_offset": -1, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": "r-1", "start_offset": 5, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": "r-1", "start_offset": 6, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": "r-1", "start_offset": 0, "end_offset": 999},
        {"source_document_id": "r", "chunk_id": "r-1", "start_offset": 0.5, "end_offset": 5},
        {"source_document_id": "r", "chunk_id": "r-1", "start_offset": True, "end_offset": 5},
    ],
)
def test_invalid_chunk_references_are_rejected(reference: dict[str, object]) -> None:
    data = response()
    data["requirements"] = [{
        "skill": "Python",
        "normalized_skill": "python",
        "importance": "required",
        "description": "Python",
        "classification": "full",
        "evidence": "Invented quotation",
        "evidence_reference": reference,
        "explanation": "Python is demonstrated.",
    }]
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(StubProvider(json.dumps(data)), "Built Python services", "Python", "r", "j")
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category in {"schema_validation", "invalid_evidence"}


def test_chunk_boundary_evidence_is_rejected() -> None:
    data = response()
    data["requirements"] = [item("Python", "required", "full", "Python\nSQL")]
    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            StubProvider(json.dumps(data)), "Python\nSQL", "Python", "r", "j",
            evidence_sources=["Python", "SQL"],
        )


def test_endpoint_sanitizes_provider_and_output_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "documents", {})
    monkeypatch.setattr(api, "chunks", ChunkStore())
    client = TestClient(api.app)
    resume = client.post("/api/documents/resume", files={"file": ("r.txt", b"Python")}).json()["id"]
    job = client.post("/api/documents/jobs", files={"file": ("j.txt", b"Python")}).json()["id"]

    class FailingProvider(LLMProvider):
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            raise ProviderError("secret provider details")

    monkeypatch.setattr(api, "provider", FailingProvider())
    result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})
    assert result.status_code == 502 and result.json()["detail"] == "Analysis provider failed."
    assert "secret" not in result.text
    monkeypatch.setattr(api, "provider", StubProvider("private malformed output"))
    result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})
    assert result.status_code == 502 and result.json()["detail"] == "Analysis provider returned invalid output."
    assert "private" not in result.text
    assert client.post("/api/analysis/invalid", params={"resume_id": resume}).status_code == 404
    assert client.post(f"/api/analysis/{job}", params={"resume_id": "invalid"}).status_code == 404


def test_endpoint_uses_bedrock_adapter_and_later_resume_chunks_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "documents", {})
    monkeypatch.setattr(api, "chunks", ChunkStore())
    settings = Settings(
        _env_file=None, aws_region="ap-southeast-2",
        bedrock_model_id="amazon.nova-lite-v1:0",
    )
    monkeypatch.setattr(api, "provider", BedrockProvider(settings))
    data = response()
    data["requirements"] = [item("Python", "required", "full", "Built Python services")]
    bedrock = Mock()
    bedrock.converse.return_value = {
        "output": {"message": {"content": [{"text": json.dumps(data)}]}}
    }
    create_client = Mock(return_value=bedrock)
    monkeypatch.setattr("app.providers.boto3.client", create_client)
    client = TestClient(api.app)
    resume_text = ("Earlier experience. " * 400) + "Built Python services"
    resume = client.post(
        "/api/documents/resume", files={"file": ("r.txt", resume_text.encode())}
    ).json()
    job = client.post(
        "/api/documents/jobs", files={"file": ("j.txt", b"Python required")}
    ).json()
    assert len(resume["chunks"]) > 5
    result = client.post(f"/api/analysis/{job['id']}", params={"resume_id": resume["id"]})
    assert result.status_code == 200
    assert result.json()["alignment_score"] == 100
    payload = bedrock.converse.call_args.kwargs
    assert payload["modelId"] == "amazon.nova-lite-v1:0"
    assert create_client.call_args.kwargs["region_name"] == "ap-southeast-2"
    sent = json.loads(payload["messages"][0]["content"][0]["text"])
    assert "Built Python services" in sent["resume"]
    assert sent["job_description"] == "Python required"
