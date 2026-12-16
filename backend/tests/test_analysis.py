import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.main as api
from app.analysis import AnalysisOutputError, analyze_documents, select_evidence_excerpt
from app.config import Settings
from app.ingestion import chunk_text
from app.models import Chunk, DocumentType, RequirementAssessment, ScoredRequirement
from app.providers import BedrockProvider, GenerationResult, LLMProvider, ProviderError
from app.scoring import calculate_alignment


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
        stop_reason: str | None = "end_turn",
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
    assert result.requirements[0].evidence == "Built Python services; SQL"
    assert result.requirements[2].evidence is None
    assert result.skills_to_develop[0].skill == "AWS"


def test_prompt_schema_keeps_public_evidence_references_only() -> None:
    provider = StubProvider(json.dumps(response()))
    analyze_documents(provider, "Built Python services; SQL", "Python SQL AWS", "r", "j")

    system_prompt, user_prompt = provider.prompts[0]
    requirement_schema = json.loads(user_prompt)["schema"]["$defs"]["RequirementAssessment"]
    properties = requirement_schema["properties"]
    assert "evidence_reference" in properties
    assert set(properties).isdisjoint({
        "source_document_id", "chunk_id", "start_offset", "end_offset", "evidence_type",
        "evidence_source",
    })
    assert "professional experience" in system_prompt
    assert "personal projects" in system_prompt
    assert "chunk-local" in system_prompt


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
        item(
            "Python",
            "required",
            classification,
            None if classification == "missing"
            else "Built Python services" if classification == "full"
            else "Python",
        )
    ]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "No Python experience." if classification == "missing" else "Built Python services; SQL",
        "Python SQL AWS",
        "resume",
        "job",
    )
    assert result.alignment_score == score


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
    ["duplicate", "empty", "classification", "evidence", "extra", "missing-field", "wrong-type"],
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
    with pytest.raises(AnalysisOutputError):
        analyze(data)


@pytest.mark.parametrize("text", ["not JSON", '{"requirements":['])
def test_invalid_and_truncated_json_are_rejected(text: str) -> None:
    with pytest.raises(AnalysisOutputError):
        analyze_documents(StubProvider(text), "Python", "Python", "r", "j")


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ('{"requirements":[', "incomplete_json"),
        ('{"requirements":"unfinished', "incomplete_json"),
        ('{"requirements": tru', "incomplete_json"),
        ('{"requirements": ???}', "invalid_json"),
        ('{"requirements": [], "requirements": []}', "invalid_json"),
        ('{"requirements": ' + json.dumps(response()) + ']', "invalid_json"),
    ],
)
def test_json_errors_have_safe_specific_diagnostics(text: str, category: str) -> None:
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(StubProvider(text), "Python", "Python", "r", "j")
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == category
    assert category in str(exc_info.value)
    assert text not in str(exc_info.value)


def test_missing_required_field_has_schema_diagnostics() -> None:
    data = response()
    del data["skills_to_develop"]
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze(data)
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "schema_validation"
    assert isinstance(exc_info.value.__cause__, ValidationError)
    assert exc_info.value.__cause__.errors()[0]["loc"] == ("skills_to_develop",)


@pytest.mark.parametrize("location", ["top_level", "requirement"])
def test_unexpected_fields_are_rejected_not_ignored(location: str) -> None:
    data = response()
    if location == "top_level":
        data["alignment_score"] = 100
    else:
        data["requirements"][0]["weight"] = 5
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze(data)
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "schema_validation"
    assert exc_info.value.__cause__.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize("suffix", [" true", " 12", " ]", ' "other"'])
def test_extra_json_fragments_are_not_silently_discarded(suffix: str) -> None:
    with pytest.raises(AnalysisOutputError):
        analyze_documents(
            StubProvider(json.dumps(response()) + suffix),
            "Built Python services; SQL", "Python SQL AWS", "r", "j",
        )


@pytest.mark.parametrize("reason", [
    "model_context_window_exceeded", "guardrail_intervened", "content_filtered",
    "tool_use", "malformed_model_output", "other",
])
def test_unsuccessful_stop_reasons_reject_even_valid_json(reason: str) -> None:
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            StubProvider(json.dumps(response()), stop_reason=reason),
            "Built Python services; SQL", "Python SQL AWS", "r", "j",
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "incomplete_response"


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


@pytest.mark.parametrize("reason", [None, "unexpected_reason"])
def test_missing_or_unknown_stop_reason_rejects_even_valid_json(
    reason: str | None,
) -> None:
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            StubProvider(json.dumps(response()), stop_reason=reason),
            "Built Python services; SQL", "Python SQL AWS", "r", "j",
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "incomplete_response"


@pytest.mark.parametrize("reason", ["end_turn", "stop_sequence"])
def test_successful_stop_reasons_allow_analysis(reason: str) -> None:
    result = analyze_documents(
        StubProvider(json.dumps(response()), stop_reason=reason),
        "Built Python services; SQL", "Python SQL AWS", "r", "j",
    )
    assert result.alignment_score == 60.0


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
    assert result.requirements[0].evidence == "Built Python services"


def test_document_global_offsets_resolve_from_the_cited_chunk_quote() -> None:
    data = response()
    data["requirements"] = [{
        "skill": "Python",
        "normalized_skill": "python",
        "importance": "required",
        "description": "Python services",
        "classification": "full",
        "evidence": "Python services",
        "evidence_reference": {
            "source_document_id": "r",
            "chunk_id": "r-1",
            "start_offset": 90,
            "end_offset": 105,
            "evidence_type": "direct",
        },
        "explanation": "Python is demonstrated.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Built Python services; SQL",
        "Python",
        "r",
        "j",
    )
    assert result.requirements[0].classification == "full"
    assert result.requirements[0].evidence == "Built Python services; SQL"


def test_out_of_range_offsets_without_a_unique_quote_are_rejected() -> None:
    data = response()
    data["requirements"] = [{
        "skill": "Python",
        "normalized_skill": "python",
        "importance": "required",
        "description": "Python services",
        "classification": "full",
        "evidence": "Invented project",
        "evidence_reference": {
            "source_document_id": "r",
            "chunk_id": "r-1",
            "start_offset": 90,
            "end_offset": 105,
            "evidence_type": "direct",
        },
        "explanation": "Python is demonstrated.",
    }]
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            StubProvider(json.dumps(data)),
            "Built Python services; SQL",
            "Python",
            "r",
            "j",
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "invalid_evidence"


def test_evidence_reference_is_presented_as_a_complete_bullet() -> None:
    source = "- Built enterprise interfaces with Angular and TypeScript."
    data = referenced_response(
        document_id="r",
        chunk_id="r-1",
        start_offset=3,
        end_offset=source.index("Angular") + len("Angular"),
    )
    data["requirements"][0].update({
        "skill": "Angular",
        "normalized_skill": "angular",
        "description": "Angular interface development",
    })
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
    ("resume", "expected_classification", "expected_score"),
    [
        ("Exposure to Angular 17.", "partial", 50),
        ("5 years of professional experience using Angular 17.", "full", 100),
        ("3 years of professional experience using Angular 17.", "partial", 50),
    ],
)
def test_version_does_not_substitute_for_required_experience_duration(
    resume: str, expected_classification: str, expected_score: float,
) -> None:
    data = response()
    data["requirements"] = [{
        "skill": "Angular",
        "normalized_skill": "angular",
        "importance": "required",
        "description": "Angular 16 or later and 5 years of professional experience",
        "classification": "partial",
        "evidence": resume,
        "explanation": "Angular evidence.",
    }]

    result = analyze_documents(
        StubProvider(json.dumps(data)), f"PROFESSIONAL EXPERIENCE\n{resume}",
        "Angular 16 or later and 5 years of professional experience", "r", "j",
    )

    requirement = result.requirements[0]
    assert requirement.classification == expected_classification
    assert result.alignment_score == expected_score
    if expected_classification == "partial":
        assert "does not establish the required 5 years" in requirement.explanation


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


@pytest.mark.parametrize("classification", ["full", "partial"])
def test_listed_skill_does_not_retain_unsupported_experience_claim(classification: str) -> None:
    data = response()
    data["requirements"] = [{
        **item("React", "required", classification, "React"),
        "explanation": "The candidate has professional React experience.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Skills:\nReact\n\nEXPERIENCE\nBuilt Python services.",
        "Professional React experience", "r", "j",
    )
    assert result.requirements[0].classification == "partial"
    assert result.requirements[0].evidence == "React"
    assert "professional" not in result.requirements[0].explanation.lower()
    assert "listed" in result.requirements[0].explanation.lower()


@pytest.mark.parametrize("heading", [
    "TECHNICAL PROFICIENCIES",
    "Technical Proficiencies:",
    "Core Competencies",
    "Technical Competencies",
    "Key Skills",
    "Areas of Expertise",
])
def test_alternative_skills_headings_do_not_prove_professional_experience(heading: str) -> None:
    data = response()
    data["requirements"] = [{
        **item("React", "required", "full", "React"),
        "description": "React development",
        "explanation": "The candidate has professional React experience.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)), f"{heading}\nReact", "React development", "r", "j",
    )
    requirement = result.requirements[0]
    assert requirement.classification == "partial"
    assert requirement.evidence == "React"
    assert "listed" in requirement.explanation.lower()
    assert "does not establish work experience" in requirement.explanation.lower()


def test_alternative_skills_heading_with_referenced_inline_evidence() -> None:
    source = "TECHNICAL PROFICIENCIES: React"
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    start = chunks[0].text.index("React")
    data = referenced_response(
        document_id="r", chunk_id=chunks[0].id, start_offset=start, end_offset=start + len("React"),
    )
    data["requirements"][0].update({
        "skill": "React", "normalized_skill": "react", "description": "React development",
        "explanation": "The candidate has professional React experience.",
    })
    result = analyze_documents(
        StubProvider(json.dumps(data)), source, "React development", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )
    assert result.requirements[0].classification == "partial"
    assert result.requirements[0].evidence == source
    assert "does not establish work experience" in result.requirements[0].explanation.lower()


def test_employment_evidence_after_alternative_skills_heading_remains_full() -> None:
    data = response()
    data["requirements"] = [{
        **item("React", "required", "full", "Built React applications professionally."),
        "explanation": "The candidate has professional React experience.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Core Competencies\nPython\n\nWORK EXPERIENCE\nBuilt React applications professionally.",
        "React development", "r", "j",
    )
    assert result.requirements[0].classification == "full"
    assert result.requirements[0].explanation == "The candidate has professional React experience."


def test_work_evidence_is_distinct_from_listed_and_missing_skills() -> None:
    data = response()
    data["requirements"] = [
        item("Python", "required", "full", "Built Python services"),
        {**item("React", "required", "full", "React"),
         "explanation": "React was used professionally."},
        item("AWS", "preferred", "missing", None),
    ]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Skills:\nReact\n\nEXPERIENCE\nBuilt Python services",
        "Python, React and AWS", "r", "j",
    )
    assert [(r.skill, r.classification, r.evidence) for r in result.requirements] == [
        ("Python", "full", "Built Python services"),
        ("React", "partial", "React"),
        ("AWS", "missing", None),
    ]
    assert "professionally" not in result.requirements[1].explanation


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
    source = "Built 🧑🏽‍💻 Python tools for résumé services"
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    quote = "🧑🏽‍💻 Python"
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

    assert result.requirements[0].evidence == source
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
    assert result.requirements[0].evidence == "Python engineer"


def test_overlap_passage_can_be_resolved_from_the_referenced_chunk() -> None:
    chunks = chunk_text(
        [(None, "abcdefghijkl Python")],
        "r",
        DocumentType.RESUME,
        owner_id="owner",
        chunk_size=12,
        overlap=3,
    )
    cited_chunk = next(chunk for chunk in chunks if "Python" in chunk.text)
    data = referenced_response(
        document_id="r", chunk_id=cited_chunk.id,
        start_offset=cited_chunk.text.index("Python"),
        end_offset=cited_chunk.text.index("Python") + len("Python"),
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

    assert result.requirements[0].evidence == cited_chunk.text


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
    assert first.requirements[0].evidence == second.requirements[0].evidence == "Python engineer"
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

    assert result.requirements[0].evidence == "Python engineer"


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


def test_professional_section_metadata_is_prompted_and_returned_from_source() -> None:
    source = (
        "PERSONAL PROJECTS\nBuilt a JavaScript demo.\n\n"
        "PROFESSIONAL EXPERIENCE\nBuilt JavaScript services."
    )
    chunks = chunk_text(
        [(3, source)], "r", DocumentType.RESUME, owner_id="owner", filename="resume.pdf"
    )
    professional = next(
        chunk for chunk in chunks if chunk.section_type == "professional_experience"
    )
    data = referenced_response(
        document_id="r",
        chunk_id=professional.id,
        start_offset=professional.text.index("Built JavaScript services."),
        end_offset=professional.text.index("Built JavaScript services.") + len("Built JavaScript services."),
    )
    data["requirements"][0].update({
        "skill": "JavaScript",
        "normalized_skill": "javascript",
        "description": "Professional JavaScript experience",
    })
    provider = StubProvider(json.dumps(data))

    result = analyze_documents(
        provider, source, "Professional JavaScript experience", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner", evidence_filename="resume.pdf",
    )

    prompt = json.loads(provider.prompts[0][1])
    prompt_source = next(
        chunk for chunk in prompt["resume_chunks"] if chunk["chunk_id"] == professional.id
    )
    assert prompt_source["filename"] == "resume.pdf"
    assert prompt_source["page_number"] == 3
    assert prompt_source["section"] == "PROFESSIONAL EXPERIENCE"
    assessment = result.requirements[0]
    assert assessment.classification == "full"
    assert assessment.evidence_source is not None
    assert assessment.evidence_source.section_type == "professional_experience"
    assert assessment.evidence_source.chunk_id == professional.id


@pytest.mark.parametrize(
    ("section", "section_type"),
    [
        ("PERSONAL PROJECTS", "personal_projects"),
        ("EDUCATION", "education"),
        ("CERTIFICATIONS", "certifications"),
        ("TECHNICAL SKILLS", "skills"),
    ],
)
def test_non_employment_sections_do_not_prove_professional_experience(
    section: str,
    section_type: str,
) -> None:
    source = f"{section}\nPython"
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=chunk.text.index("Python"),
        end_offset=chunk.text.index("Python") + len("Python"),
    )
    data["requirements"][0].update({
        "skill": "Python",
        "normalized_skill": "python",
        "description": "5 years of professional Python experience",
    })

    result = analyze_documents(
        StubProvider(json.dumps(data)),
        source,
        "5 years of professional Python experience",
        "r",
        "j",
        evidence_chunks=chunks,
        evidence_owner_id="owner",
    )

    assessment = result.requirements[0]
    assert assessment.classification == "partial"
    assert assessment.evidence_source is not None
    assert assessment.evidence_source.section_type == section_type
    assert "professional experience" not in assessment.explanation.lower() or (
        "not professional experience" in assessment.explanation.lower()
        or "does not establish professional" in assessment.explanation.lower()
    )


@pytest.mark.parametrize(
    (
        "heading",
        "passage",
        "skill",
        "description",
        "citation",
        "expected_classification",
        "expected_section_type",
    ),
    [
        (
            "PROFESSIONAL SUMMARY",
            "Managed office inventory while my professional experience lists Python.",
            "Python",
            "professional Python experience",
            "Managed office inventory while my professional experience lists Python.",
            "partial",
            "other",
        ),
        (
            "TECHNICAL SKILLS",
            "Python, FastAPI",
            "Python",
            "professional experience using Python and FastAPI",
            "Python, FastAPI",
            "partial",
            "skills",
        ),
        (
            "PERSONAL PROJECTS",
            "Built a personal project using AWS Lambda.",
            "AWS",
            "professional AWS experience operating production cloud services",
            "Built a personal project using AWS Lambda.",
            "partial",
            "personal_projects",
        ),
        (
            "PROFESSIONAL EXPERIENCE",
            "Built and maintained services using Python and FastAPI for customer applications.",
            "Python and FastAPI",
            "professional Python and FastAPI experience",
            "Built and maintained services using Python and FastAPI for customer applications.",
            "full",
            "professional_experience",
        ),
        (
            "PROFESSIONAL EXPERIENCE",
            "Managed office inventory.",
            "Python",
            "professional Python experience",
            "Managed office inventory.",
            "missing",
            None,
        ),
        (
            "UNCLASSIFIED NOTES",
            "Managed office inventory while my professional experience lists Python.",
            "Python",
            "professional Python experience",
            "Managed office inventory while my professional experience lists Python.",
            "partial",
            None,
        ),
        (
            "EMPLOYMENT HISTORY",
            "Built Python services for customer applications.",
            "Python",
            "professional Python experience",
            "Built Python services for customer applications.",
            "full",
            "professional_experience",
        ),
    ],
)
def test_professional_experience_requires_validated_professional_section(
    heading: str,
    passage: str,
    skill: str,
    description: str,
    citation: str,
    expected_classification: str,
    expected_section_type: str | None,
) -> None:
    source = f"{heading}\n{passage}"
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = next(chunk for chunk in chunks if citation in chunk.text)
    start = chunk.text.index(citation)
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=start,
        end_offset=start + len(citation),
    )
    data["requirements"][0].update({
        "skill": skill,
        "normalized_skill": skill.casefold(),
        "description": description,
    })

    result = analyze_documents(
        StubProvider(json.dumps(data)),
        source,
        description,
        "r",
        "j",
        evidence_chunks=chunks,
        evidence_owner_id="owner",
    )

    assessment = result.requirements[0]
    assert assessment.classification == expected_classification
    assert result.alignment_score == {
        "full": 100,
        "partial": 50,
        "missing": 0,
    }[expected_classification]
    if expected_classification == "missing":
        assert assessment.evidence is None
        assert assessment.evidence_reference is None
        assert assessment.evidence_source is None
    else:
        assert assessment.evidence == citation
        assert assessment.evidence_source is not None
        assert assessment.evidence_source.document_id == "r"
        assert assessment.evidence_source.section_type == expected_section_type
        assert assessment.evidence_source.chunk_id == chunk.id


def test_similar_technology_and_unrelated_valid_quote_cannot_support_a_claim() -> None:
    source = "PROFESSIONAL EXPERIENCE\nUsed JavaScript in browser applications."
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    start = chunk.text.index("Used JavaScript")
    end = start + len("Used JavaScript in browser applications.")
    data = response()
    data["requirements"] = [
        {
            **item("Java", "required", "full", None),
            "evidence_reference": {
                "source_document_id": "r", "chunk_id": chunk.id,
                "start_offset": start, "end_offset": end,
                "evidence_type": "direct",
            },
        },
        {
            **item("JavaScript", "required", "full", None),
            "evidence_reference": {
                "source_document_id": "r", "chunk_id": chunk.id,
                "start_offset": start, "end_offset": end,
                "evidence_type": "direct",
            },
        },
    ]

    result = analyze_documents(
        StubProvider(json.dumps(data)), source,
        "Java and JavaScript development", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    assert [(entry.skill, entry.classification, entry.evidence) for entry in result.requirements] == [
        ("Java", "missing", None),
        ("JavaScript", "full", "Used JavaScript in browser applications."),
    ]


def test_unrelated_span_is_replaced_with_matching_skill_evidence_from_same_chunk() -> None:
    source = (
        "PROFESSIONAL EXPERIENCE\nBuilt JavaScript dashboards. "
        "Maintained Python services."
    )
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    start = chunk.text.index("JavaScript")
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=start,
        end_offset=start + len("JavaScript"),
    )
    data["requirements"][0].update({
        "skill": "Python",
        "normalized_skill": "python",
        "description": "Python development",
    })

    result = analyze_documents(
        StubProvider(json.dumps(data)), source, "Python development", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    assert result.requirements[0].classification == "full"
    assert "maintained python services" in result.requirements[0].evidence.lower()
    assert "JavaScript" not in result.requirements[0].evidence


def test_professional_section_cannot_be_described_as_a_personal_project() -> None:
    source = "PROFESSIONAL EXPERIENCE\nBuilt Python services."
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=chunk.text.index("Python"),
        end_offset=chunk.text.index("Python") + len("Python"),
    )
    data["requirements"][0]["explanation"] = (
        "The candidate completed a personal project using Python."
    )

    result = analyze_documents(
        StubProvider(json.dumps(data)), source, "Python development", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    assert result.requirements[0].classification == "full"
    assert "personal project" not in result.requirements[0].explanation.lower()
    assert "Professional Experience" in result.requirements[0].explanation


def test_skill_list_overrules_model_missing_but_stays_limited() -> None:
    source = "TECHNICAL SKILLS\nReact"
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    data = response()
    data["requirements"] = [item("React", "required", "missing", None)]

    result = analyze_documents(
        StubProvider(json.dumps(data)), source, "React experience", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    requirement = result.requirements[0]
    assert requirement.classification == "partial"
    assert requirement.evidence == "React"
    assert requirement.evidence_source is not None
    assert requirement.evidence_source.section_type == "skills"
    assert "does not establish demonstrated experience" in requirement.explanation


@pytest.mark.parametrize("model_output", ["cited", "unrelated", "missing", "no_reference"])
def test_pilot_python_fastapi_evidence_survives_model_output(model_output: str) -> None:
    source = (
        "Professional Experience\n"
        "Northstar Systems - Backend Engineer, 2022-2024: Built and maintained production "
        "services using Python and FastAPI on AWS. Operated AWS Lambda and S3 for deployed customer workloads."
    )
    job = (
        "Backend Engineer\nRequired: build and maintain production APIs with Python and FastAPI; "
        "professional AWS experience operating production cloud services."
    )
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    chunk = chunks[0]
    skill = "build and maintain production APIs with Python and FastAPI"
    python = item(skill, "required", "missing" if model_output == "missing" else "full", None)
    if model_output in {"cited", "unrelated"}:
        quote = "Python and FastAPI" if model_output == "cited" else "AWS Lambda"
        start = chunk.text.index(quote)
        python["evidence_reference"] = {
            "source_document_id": "r", "chunk_id": chunk.id,
            "start_offset": start, "end_offset": start + len(quote), "evidence_type": "direct",
        }
    aws = item("professional AWS experience operating production cloud services", "required", "full", None)
    start = chunk.text.index("AWS Lambda")
    aws["evidence_reference"] = {
        "source_document_id": "r", "chunk_id": chunk.id,
        "start_offset": start, "end_offset": start + len("AWS Lambda"), "evidence_type": "direct",
    }
    provider = StubProvider(json.dumps({
        "requirements": [python, aws], "resume_recommendations": [], "skills_to_develop": [],
    }))

    result = analyze_documents(provider, source, job, "r", "j", evidence_chunks=chunks, evidence_owner_id="owner")

    prompt = json.loads(provider.prompts[0][1])
    assert prompt["resume_chunks"][0]["text"] == chunk.text
    assert prompt["resume_chunks"][0]["section_type"] == "professional_experience"
    assert prompt["job_description"] == job
    assert [requirement.classification for requirement in result.requirements] == ["full", "full"]
    assert result.alignment_score == 100
    assert "Python and FastAPI" in result.requirements[0].evidence
    assert result.requirements[0].evidence_source.chunk_id == chunk.id


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Skills\nPython", ("partial", "missing")),
        ("Personal Projects\nBuilt a personal project using FastAPI on AWS.", ("partial", "partial")),
        ("Professional Experience\nBuilt and maintained production services using Python on AWS.", ("partial", "partial")),
        ("Professional Experience\nBuilt services without Python and FastAPI or AWS.", ("missing", "missing")),
        ("Professional Experience\nPython and FastAPI are not used; AWS is not used.", ("missing", "missing")),
    ],
)
def test_pilot_missing_assessments_use_only_verified_section_evidence(source: str, expected: tuple[str, str]) -> None:
    skill = "build and maintain production APIs with Python and FastAPI"
    job = f"Required: {skill}; professional AWS experience operating production cloud services."
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    data = {
        "requirements": [
            item(skill, "required", "missing", None),
            item("professional AWS experience operating production cloud services", "required", "missing", None),
        ],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert tuple(requirement.classification for requirement in result.requirements) == expected
    for requirement in result.requirements:
        if requirement.classification == "missing":
            assert requirement.evidence is None
        else:
            assert requirement.evidence_source is not None
            assert requirement.evidence in chunks[0].text


def test_missing_one_technology_does_not_hide_independently_supported_aws() -> None:
    source = "Professional Experience\nBuilt and maintained production services using Python on AWS."
    job = "Required: build and maintain production APIs with Python and FastAPI; professional AWS experience."
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    chunk = chunks[0]
    aws = item("AWS", "required", "full", "AWS")
    aws["description"] = "professional AWS experience"
    data = {
        "requirements": [
            item("build and maintain production APIs with Python and FastAPI", "required", "full", None),
            aws,
        ],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    data["requirements"][0]["evidence_reference"] = {
        "source_document_id": "r", "chunk_id": chunk.id,
        "start_offset": chunk.text.index("AWS"), "end_offset": chunk.text.index("AWS") + 3,
        "evidence_type": "direct",
    }
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert [entry.classification for entry in result.requirements] == ["partial", "full"]
    assert result.alignment_score == 75


@pytest.mark.parametrize("classification", ["full", "partial"])
def test_uncited_unsupported_model_claim_is_not_accepted(classification: str) -> None:
    data = {
        "requirements": [item("Kubernetes", "required", classification, None)],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    result = analyze_documents(
        StubProvider(json.dumps(data)), "Professional Experience\nBuilt Python services.",
        "Kubernetes required", "r", "j",
    )
    assert result.requirements[0].classification == "missing"
    assert result.requirements[0].evidence is None


def test_fallback_does_not_assume_additional_requirements_or_negated_use() -> None:
    skill = "Python/FastAPI"
    job = "Python/FastAPI with 5 years of professional experience."
    data = {
        "requirements": [{**item(skill, "required", "missing", None), "description": job}],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    source = "Professional Experience\nBuilt and maintained production services using Python and FastAPI on AWS."
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert result.requirements[0].classification == "partial"

    source = "Professional Experience\nDid not build and maintain production services using Python and FastAPI."
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    data["requirements"][0]["description"] = skill
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert result.requirements[0].classification != "full"


def test_compact_professional_requirement_matches_separately_written_technologies() -> None:
    source = "Professional Experience: Built and maintained production services using Python and FastAPI on AWS."
    job = "Required: professional Python/FastAPI production experience."
    skill = "professional Python/FastAPI production experience"
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    data = {
        "requirements": [item(skill, "required", "missing", None)],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert result.requirements[0].classification == "full"
    assert result.requirements[0].evidence_source.section_type == "professional_experience"


def test_personal_aws_citation_does_not_establish_professional_aws_experience() -> None:
    source = "Personal Projects\nDeployed a personal demo to AWS Lambda."
    job = "professional AWS experience operating production cloud services"
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    data = {
        "requirements": [{**item("AWS", "required", "full", "AWS Lambda"), "description": job}],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert result.requirements[0].classification == "partial"
    assert result.requirements[0].evidence_source.section_type == "personal_projects"


def test_combined_skill_mention_does_not_inherit_unrelated_professional_work() -> None:
    source = "Professional Experience\nBuilt Java services while learning Python and FastAPI."
    job = "Python/FastAPI production experience"
    chunks = chunk_text([(None, source)], "r", DocumentType.RESUME, owner_id="owner")
    data = {
        "requirements": [item("Python/FastAPI", "required", "full", "Python and FastAPI")],
        "resume_recommendations": [], "skills_to_develop": [],
    }
    result = analyze_documents(StubProvider(json.dumps(data)), source, job, "r", "j", evidence_chunks=chunks)
    assert result.requirements[0].classification == "partial"


@pytest.mark.parametrize(
    ("skill", "description", "resume", "model_classification", "expected"),
    [
        (
            "Azure",
            "Azure cloud experience",
            "Professional Experience\nBuilt services with Microsoft Azure Functions.",
            "full",
            "full",
        ),
        (
            "GCP",
            "GCP cloud experience",
            "Professional Experience\nDeployed workloads using Google Cloud Run.",
            "full",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "Professional Experience\nBuilt services using S3 and AWS Lambda.",
            "full",
            "full",
        ),
        (
            "Azure",
            "Azure cloud experience",
            "Professional Experience\nBuilt services using AWS Lambda and S3.",
            "full",
            "missing",
        ),
        (
            "GCP",
            "GCP cloud experience",
            "Professional Experience\nBuilt services on Microsoft Azure.",
            "full",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "Professional Experience\nBuilt services on Google Cloud Platform.",
            "full",
            "missing",
        ),
        (
            "Azure",
            "Azure cloud experience",
            "Skills\nAzure",
            "partial",
            "partial",
        ),
        (
            "GCP",
            "GCP cloud experience",
            "Professional Experience\nFamiliar with Google Cloud Platform.",
            "full",
            "partial",
        ),
        (
            "Azure",
            "Azure cloud experience",
            "Professional Experience\nBuilt services with Microsoft Azure Functions.",
            "partial",
            "partial",
        ),
        (
            "Cloud",
            "AWS cloud experience",
            "Professional Experience\nBuilt services on Microsoft Azure.",
            "full",
            "missing",
        ),
    ],
)
def test_generalized_cloud_provider_evidence_is_vendor_specific(
    skill: str,
    description: str,
    resume: str,
    model_classification: str,
    expected: str,
) -> None:
    data = response()
    data["requirements"] = [{
        "skill": skill,
        "normalized_skill": skill.casefold(),
        "importance": "required",
        "description": description,
        "classification": model_classification,
        "evidence": resume.splitlines()[-1],
        "explanation": "Provider evidence.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        resume,
        description,
        "r",
        "j",
    )
    requirement = result.requirements[0]
    assert requirement.classification == expected, (skill, resume)
    if expected == "missing":
        assert requirement.evidence is None
    else:
        assert requirement.evidence == resume.splitlines()[-1]


@pytest.mark.parametrize(
    ("skill", "description", "resume", "expected"),
    [
        (
            "Database",
            "PostgreSQL database experience",
            "Professional Experience\nBuilt database services.",
            "missing",
        ),
        (
            "Database",
            "PostgreSQL database experience",
            "Professional Experience\nBuilt PostgreSQL database services.",
            "full",
        ),
        (
            "Cache",
            "Redis cache experience",
            "Professional Experience\nBuilt cache services.",
            "missing",
        ),
        (
            "Cache",
            "Redis cache experience",
            "Professional Experience\nBuilt Redis cache services.",
            "full",
        ),
        (
            "Cloud",
            "Cloud platform experience",
            "Professional Experience\nBuilt cloud services.",
            "full",
        ),
    ],
)
def test_named_technology_evidence_is_required_beyond_generic_category(
    skill: str, description: str, resume: str, expected: str
) -> None:
    data = response()
    data["requirements"] = [{
        "skill": skill,
        "normalized_skill": skill.casefold(),
        "importance": "required",
        "description": description,
        "classification": "full",
        "evidence": resume.splitlines()[-1],
        "explanation": "Technology evidence.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)), resume, description, "r", "j"
    )
    requirement = result.requirements[0]
    assert requirement.classification == expected, (skill, resume)
    if expected == "missing":
        assert requirement.evidence is None


@pytest.mark.parametrize(
    ("resume", "expected"),
    [
        ("Professional Experience\nBuilt React 18 services.", "full"),
        ("Professional Experience\nBuilt React 17 services.", "partial"),
        ("Professional Experience\nBuilt React services.", "partial"),
        ("Skills\nReact 18", "partial"),
        ("Professional Experience\nFamiliar with React 18.", "partial"),
    ],
)
def test_react_versions_use_generic_version_comparison(
    resume: str, expected: str
) -> None:
    data = response()
    data["requirements"] = [{
        "skill": "React",
        "normalized_skill": "react",
        "importance": "required",
        "description": "React 18 or later",
        "classification": "full",
        "evidence": resume.splitlines()[-1],
        "explanation": "React evidence.",
    }]
    result = analyze_documents(
        StubProvider(json.dumps(data)), resume, "React 18 or later", "r", "j"
    )
    assert result.requirements[0].classification == expected


@pytest.mark.parametrize(
    ("skill", "resume", "expected"),
    [
        ("Python", "Professional Experience\nBuilt Python services.", "full"),
        ("Python", "Professional Experience\nFamiliar with Python concepts.", "partial"),
        ("Python", "Professional Experience\nTheoretical knowledge of Python.", "partial"),
        ("Java", "Professional Experience\nDeveloped Java services.", "full"),
        ("Java", "Professional Experience\nStudied Java in a course.", "partial"),
        ("Go", "Professional Experience\nBuilt Go microservices.", "full"),
        ("Go", "Professional Experience\nRead about Go.", "partial"),
    ],
)
def test_direct_experience_is_distinct_from_theoretical_familiarity(
    skill: str, resume: str, expected: str
) -> None:
    data = response()
    data["requirements"] = [item(skill, "required", "full", resume.splitlines()[-1])]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        resume,
        f"{skill} development",
        "r",
        "j",
    )
    assert result.requirements[0].classification == expected


def test_project_mentions_and_absent_skills_do_not_become_full() -> None:
    data = response()
    data["requirements"] = [
        item("Rust", "required", "full", "Built Rust utilities for a hobby project."),
        item("Kubernetes", "required", "missing", None),
    ]
    resume = "Personal Projects\nBuilt Rust utilities for a hobby project."
    result = analyze_documents(
        StubProvider(json.dumps(data)), resume, "Rust and Kubernetes required", "r", "j"
    )
    assert [entry.classification for entry in result.requirements] == ["partial", "missing"]


def test_general_compound_requirement_works_without_demo_specific_phrasing() -> None:
    resume = (
        "Professional Experience\n"
        "Built and deployed production services using Go and Docker."
    )
    job = "Required: Go/Docker production experience."
    data = response()
    data["requirements"] = [
        item("Go/Docker", "required", "missing", None),
    ]
    result = analyze_documents(
        StubProvider(json.dumps(data)), resume, job, "r", "j"
    )
    assert result.requirements[0].classification == "full"
    assert "Go and Docker" in result.requirements[0].evidence


def test_required_and_preferred_weights_are_preserved_in_generalized_checks() -> None:
    data = response()
    data["requirements"] = [
        item("Python", "required", "full", "Built Python services"),
        item("Go", "required", "partial", "Go"),
        item("Azure", "preferred", "full", "Deployed services using Microsoft Azure."),
    ]
    result = analyze_documents(
        StubProvider(json.dumps(data)),
        "Built Python services\nGo\nDeployed services using Microsoft Azure.",
        "Python, Go, and Azure cloud experience",
        "r",
        "j",
    )
    assert [(entry.skill, entry.importance) for entry in result.requirements] == [
        ("Python", "required"),
        ("Go", "required"),
        ("Azure", "preferred"),
    ]
    assert result.alignment_score == 80


def test_pilot_analysis_endpoint_uses_all_uploaded_chunks_and_verified_evidence(
    monkeypatch: pytest.MonkeyPatch, loopback_client: TestClient,
) -> None:
    class PilotProvider(LLMProvider):
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            prompt = json.loads(user_prompt)
            chunk = next(c for c in prompt["resume_chunks"] if c["section_type"] == "professional_experience")
            start = chunk["text"].index("AWS Lambda")
            python = item("build and maintain production APIs with Python and FastAPI", "required", "full", None)
            aws = item("professional AWS experience operating production cloud services", "required", "full", None)
            for requirement in (python, aws):
                requirement["evidence_reference"] = {
                    "source_document_id": chunk["document_id"], "chunk_id": chunk["chunk_id"],
                    "start_offset": start, "end_offset": start + len("AWS Lambda"), "evidence_type": "direct",
                }
            return GenerationResult(json.dumps({
                "requirements": [python, aws], "resume_recommendations": [], "skills_to_develop": [],
            }), stop_reason="end_turn")

    monkeypatch.setitem(api.app.state._state, "provider", PilotProvider())
    source = (
        "Skills\nPython\n\nProfessional Experience\nNorthstar Systems - Backend Engineer, 2022-2024: "
        "Built and maintained production services using Python and FastAPI on AWS. "
        "Operated AWS Lambda and S3 for deployed customer workloads."
    )
    job = (
        "Backend Engineer\nRequired: build and maintain production APIs with Python and FastAPI; "
        "professional AWS experience operating production cloud services."
    )
    resume = loopback_client.post("/api/documents/resume", files={"file": ("r.txt", source.encode())}).json()
    job_document = loopback_client.post("/api/documents/jobs", files={"file": ("j.txt", job.encode())}).json()
    result = loopback_client.post(f"/api/analysis/{job_document['id']}", params={"resume_id": resume["id"]})
    assert result.status_code == 200
    body = result.json()
    assert body["alignment_score"] == 100
    assert [entry["classification"] for entry in body["requirements"]] == ["full", "full"]
    assert body["requirements"][0]["evidence_source"]["section_type"] == "professional_experience"
    assert "Python and FastAPI" in body["requirements"][0]["evidence"]


def test_missing_employment_duration_is_not_calculated_from_resume_dates() -> None:
    source = "PROFESSIONAL EXPERIENCE\nBuilt Python services for Acme (2020-2023)."
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=chunk.text.index("Python"),
        end_offset=chunk.text.index("Python") + len("Python"),
    )
    data["requirements"][0]["description"] = (
        "5 years of professional Python experience"
    )

    provider = StubProvider(json.dumps(data))
    result = analyze_documents(
        provider, source,
        "5 years of professional Python experience", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    assert result.requirements[0].classification == "partial"
    assert "does not establish the required 5 years" in result.requirements[0].explanation
    assert "2020-2023" in json.loads(provider.prompts[0][1])["resume"]


def test_conflicting_duration_and_date_evidence_is_acknowledged() -> None:
    source = (
        "PROFESSIONAL EXPERIENCE\n"
        "Python services at Acme, 2020-2023, 3 years of Python experience.\n"
        "Python services at Acme, 2021-2024, 5 years of Python experience."
    )
    chunks = chunk_text(
        [(None, source)], "r", DocumentType.RESUME, owner_id="owner"
    )
    chunk = chunks[0]
    data = referenced_response(
        document_id="r",
        chunk_id=chunk.id,
        start_offset=chunk.text.index("Python"),
        end_offset=chunk.text.index("Python") + len("Python"),
    )
    data["requirements"][0]["description"] = (
        "5 years of professional Python experience"
    )

    result = analyze_documents(
        StubProvider(json.dumps(data)), source,
        "5 years of professional Python experience", "r", "j",
        evidence_chunks=chunks, evidence_owner_id="owner",
    )

    assert result.requirements[0].classification == "partial"
    assert "conflicting or ambiguous" in result.requirements[0].explanation
    assert "tenure was not calculated" in result.requirements[0].explanation


def test_model_cannot_add_a_requirement_absent_from_the_selected_job() -> None:
    data = response()
    data["requirements"] = [item("Kubernetes", "required", "missing", None)]
    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze_documents(
            StubProvider(json.dumps(data)),
            "Python",
            "Required: Python",
            "r",
            "j",
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "unsupported_job_requirement"


def test_model_cannot_forge_public_source_metadata() -> None:
    data = response()
    data["requirements"] = [item("Python", "required", "full", "Built Python services")]
    data["requirements"][0]["evidence_source"] = {
        "document_id": "r", "filename": "other.txt", "page_number": 99,
        "section": "PROFESSIONAL EXPERIENCE",
        "section_type": "professional_experience", "chunk_id": "r-forged",
    }

    with pytest.raises(AnalysisOutputError) as exc_info:
        analyze(data)

    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "model_supplied_source_metadata"


def test_endpoint_sanitizes_provider_and_output_errors(monkeypatch: pytest.MonkeyPatch, loopback_client: TestClient) -> None:
    client = loopback_client
    resume = client.post("/api/documents/resume", files={"file": ("r.txt", b"Python")}).json()["id"]
    job = client.post("/api/documents/jobs", files={"file": ("j.txt", b"Python")}).json()["id"]

    class FailingProvider(LLMProvider):
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            raise ProviderError("secret provider details")

    monkeypatch.setitem(api.app.state._state, "provider", FailingProvider())
    result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})
    assert result.status_code == 502 and result.json()["detail"] == "Analysis provider failed."
    assert "secret" not in result.text
    monkeypatch.setitem(api.app.state._state, "provider", StubProvider("private malformed output"))
    result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})
    assert result.status_code == 502 and result.json()["detail"] == "Analysis provider returned invalid output."
    assert "private" not in result.text
    assert client.post("/api/analysis/invalid", params={"resume_id": resume}).status_code == 404
    assert client.post(f"/api/analysis/{job}", params={"resume_id": "invalid"}).status_code == 404


def test_endpoint_uses_bedrock_adapter_and_later_resume_chunks_offline(
    monkeypatch: pytest.MonkeyPatch, loopback_client: TestClient,
) -> None:
    settings = Settings(
        _env_file=None, aws_region="ap-southeast-2",
        bedrock_model_id="amazon.nova-lite-v1:0",
    )
    monkeypatch.setitem(api.app.state._state, "provider", BedrockProvider(settings))
    data = response()
    data["requirements"] = [item("Python", "required", "full", "Built Python services")]
    bedrock = Mock()
    bedrock.converse.return_value = {
        "output": {"message": {"content": [{"text": json.dumps(data)}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 100, "outputTokens": 150},
    }
    create_client = Mock(return_value=bedrock)
    monkeypatch.setattr("app.providers.boto3.client", create_client)
    client = loopback_client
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


def test_endpoint_reports_bedrock_token_limit_without_exposing_output(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, loopback_client: TestClient,
) -> None:
    settings = Settings(
        _env_file=None, aws_region="example-region", bedrock_model_id="example-model",
    )
    monkeypatch.setitem(api.app.state._state, "provider", BedrockProvider(settings))
    bedrock = Mock()
    bedrock.converse.return_value = {
        "output": {"message": {"content": [{"text": '{"requirements":["SECRET'}]}},
        "stopReason": "max_tokens",
        "usage": {"outputTokens": 2048},
    }
    monkeypatch.setattr("app.providers.boto3.client", Mock(return_value=bedrock))
    client = loopback_client
    resume = client.post("/api/documents/resume", files={"file": ("r.txt", b"Python")}).json()["id"]
    job = client.post("/api/documents/jobs", files={"file": ("j.txt", b"Python")}).json()["id"]

    with caplog.at_level("ERROR", logger="app.main"):
        result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})

    assert result.status_code == 502
    assert result.json()["detail"] == "Analysis provider returned invalid output."
    assert "token_limit_truncation" in caplog.text
    assert "2048" in caplog.text
    assert "SECRET" not in caplog.text
    assert bedrock.converse.call_count == 1


def test_endpoint_accepts_complete_analysis_larger_than_previous_token_cap(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    loopback_client: TestClient,
) -> None:
    settings = Settings(
        _env_file=None, aws_region="example-region", bedrock_model_id="example-model",
    )
    monkeypatch.setitem(api.app.state._state, "provider", BedrockProvider(settings))
    data = response()
    data["requirements"] = []
    for index in range(60):
        skill = f"Skill {index}"
        requirement = item(skill, "required", "missing", None)
        requirement["description"] = f"The role needs {skill}; " + "qualification detail " * 5
        requirement["explanation"] = f"No resume evidence for {skill}; " + "evidence detail " * 5
        data["requirements"].append(requirement)
    data["resume_recommendations"] = []
    data["skills_to_develop"] = []
    generated_json = json.dumps(data)
    assert len(generated_json) > 8192

    bedrock = Mock()
    bedrock.converse.return_value = {
        "output": {"message": {"content": [{"text": generated_json}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1200, "outputTokens": 3000},
    }
    monkeypatch.setattr("app.providers.boto3.client", Mock(return_value=bedrock))
    client = loopback_client
    resume = client.post(
        "/api/documents/resume", files={"file": ("r.txt", b"SECRET_RESUME")}
    ).json()["id"]
    job_text = " ".join(f"Skill {index}" for index in range(60))
    job = client.post(
        "/api/documents/jobs", files={"file": ("j.txt", job_text.encode())}
    ).json()["id"]

    with caplog.at_level("INFO", logger="app.providers"):
        result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})

    assert result.status_code == 200
    assert len(result.json()["requirements"]) == 60
    assert bedrock.converse.call_args.kwargs["inferenceConfig"]["maxTokens"] == 4096
    assert "input_tokens=1200" in caplog.text
    assert "output_tokens=3000" in caplog.text
    assert "latency_ms=" in caplog.text
    assert "SECRET_RESUME" not in caplog.text
    assert "SECRET_JOB" not in caplog.text


def test_schema_diagnostics_do_not_log_untrusted_field_names(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, loopback_client: TestClient,
) -> None:
    data = response()
    data["SECRET_TOP_LEVEL"] = "value"
    data["requirements"][0]["SECRET_NESTED"] = "value"
    monkeypatch.setitem(api.app.state._state, "provider", StubProvider(json.dumps(data)))
    client = loopback_client
    resume = client.post("/api/documents/resume", files={"file": ("r.txt", b"Python")}).json()["id"]
    job = client.post("/api/documents/jobs", files={"file": ("j.txt", b"Python")}).json()["id"]

    with caplog.at_level("ERROR", logger="app.main"):
        result = client.post(f"/api/analysis/{job}", params={"resume_id": resume})

    assert result.status_code == 502
    assert "schema_validation" in caplog.text
    assert "<other>" in caplog.text
    assert "SECRET" not in caplog.text


def _single_requirement(
    skill: str,
    description: str,
    resume: str,
    *,
    model_classification: str = "full",
) -> RequirementAssessment:
    data = response()
    data["requirements"] = [{
        "skill": skill,
        "normalized_skill": skill.casefold(),
        "importance": "required",
        "description": description,
        "classification": model_classification,
        "evidence": resume.splitlines()[-1],
        "explanation": "Regression case for deterministic refinement.",
    }]
    return analyze_documents(
        StubProvider(json.dumps(data)), resume, description, "r", "j"
    ).requirements[0]


@pytest.mark.parametrize(
    ("description", "resume", "expected"),
    [
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt React services for 18 months.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18 for 18 months.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18-month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 3-year migration.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18 for 6 months.",
            "full",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt React services in 2024.",
            "partial",
        ),
        (
            "5+ years of Python development",
            "PROFESSIONAL EXPERIENCE\nBuilt Python 6 microservices.",
            "partial",
        ),
        (
            "Python 3+ years",
            "PROFESSIONAL EXPERIENCE\nBuilt Python 2 microservices.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt React 18 services.",
            "full",
        ),
        (
            "5+ years of Python development",
            "PROFESSIONAL EXPERIENCE\n5 years of professional experience using Python.",
            "full",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n6 years of applied Python experience.",
            "full",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n2024 Python migration project.",
            "partial",
        ),
        (
            "Python 3 or later",
            "PROFESSIONAL EXPERIENCE\nUsed Python 3.11 in production.",
            "full",
        ),
    ],
)
def test_version_parsing_excludes_durations_unrelated_quantities_and_calendar_years(
    description: str, resume: str, expected: str
) -> None:
    requirement = _single_requirement("Python" if "Python" in description else "React",
                                      description, resume)
    assert requirement.classification == expected, resume


@pytest.mark.parametrize(
    ("description", "resume", "expected"),
    [
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n6 years of Java experience; used Python.",
            "partial",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n6 years of Java experience using Python.",
            "partial",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n6 years of Java experience and 2 years of Python experience.",
            "partial",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\nDeveloped 6 years of Java experience and 5 years of Python experience.",
            "full",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n5 years of professional experience using Python.",
            "full",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n6 years of applied Python experience.",
            "full",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\nJava experience: 6 years, Python experience: 2 years.",
            "partial",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\nDeveloped Python experience: 6 years, Java experience: 5 years.",
            "full",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\n2020-2024 Java developer; 6 years of Java experience; used Python.",
            "partial",
        ),
        (
            "Python 5+ years",
            "PROFESSIONAL EXPERIENCE\nUsed Python; 6 years of Java experience.",
            "partial",
        ),
    ],
)
def test_experience_duration_is_attributed_only_to_the_requirement_technology(
    description: str, resume: str, expected: str
) -> None:
    requirement = _single_requirement("Python", description, resume)
    assert requirement.classification == expected, resume


@pytest.mark.parametrize(
    ("description", "resume", "expected"),
    [
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18-month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18–month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18—month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18--month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18 - month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React version 18-month project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18 months project.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18 services.",
            "full",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nUsed React 18.2 in production.",
            "full",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nWorked with React versions 12 through 19.",
            "full",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nWorked with React versions 12 through 15.",
            "partial",
        ),
        (
            "Python 3 or later",
            "PROFESSIONAL EXPERIENCE\nUsed Python 3.11 in production.",
            "full",
        ),
        (
            "Python 3 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt Python 6 microservices.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt React services in 2024.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt React services for 18 months.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nBuilt React services from 2020-2024.",
            "partial",
        ),
        (
            "React 18 or later",
            "PROFESSIONAL EXPERIENCE\nProvided React 24/7 support.",
            "partial",
        ),
    ],
)
def test_technology_versions_exclude_durations_and_unrelated_numbers(
    description: str, resume: str, expected: str
) -> None:
    skill = "Python" if "Python" in description else "React"
    requirement = _single_requirement(skill, description, resume)
    assert requirement.classification == expected, resume


@pytest.mark.parametrize(
    ("skill", "description", "resume", "expected"),
    [
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nDeveloped Java lambda expressions.",
            "missing",
        ),
        (
            "GCP",
            "GCP cloud experience",
            "PROFESSIONAL EXPERIENCE\nBuilt cloud functions with AWS Lambda.",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nBuilt analytics pipelines with Amazon Redshift.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nRan containers on AWS Fargate.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nExposed APIs through Amazon API Gateway.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nSent email with Amazon SES.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nOrchestrated workflows with AWS Step Functions.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nMigrated workloads from AWS to Microsoft Azure.",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nStopped using AWS last year.",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nUsed Azure services exclusively.",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nDeployed workloads using ECS Fargate.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nIntegrated API Gateway and Step Functions.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nIntegrated Amazon SES.",
            "full",
        ),
        (
            "Azure",
            "Azure cloud experience",
            "PROFESSIONAL EXPERIENCE\nMigrated workloads from AWS to Microsoft Azure.",
            "full",
        ),
        (
            "AWS or Azure",
            "AWS or Azure",
            "PROFESSIONAL EXPERIENCE\nBuilt services on Microsoft Azure.",
            "full",
        ),
        (
            "AWS and Azure",
            "AWS and Azure",
            "PROFESSIONAL EXPERIENCE\nBuilt services on Microsoft Azure.",
            "missing",
        ),
        (
            "Cloud",
            "AWS cloud experience required",
            "PROFESSIONAL EXPERIENCE\nBuilt services on Microsoft Azure.",
            "missing",
        ),
        (
            "Cloud",
            "AWS or Azure experience",
            "PROFESSIONAL EXPERIENCE\nBuilt services on Microsoft Azure.",
            "full",
        ),
    ],
)
def test_cloud_provider_detection_handles_aliases_migration_and_alternatives(
    skill: str, description: str, resume: str, expected: str
) -> None:
    requirement = _single_requirement(skill, description, resume)
    assert requirement.classification == expected
    if expected == "missing":
        assert requirement.evidence is None


@pytest.mark.parametrize(
    ("skill", "description", "resume", "expected"),
    [
        (
            "Python",
            "Python development",
            "PROFESSIONAL EXPERIENCE\nPython, Java are not used.",
            "missing",
        ),
        (
            "Python",
            "Python development",
            "PROFESSIONAL EXPERIENCE\nPython is not only used but required.",
            "full",
        ),
        (
            "Python",
            "Python development",
            "PROFESSIONAL EXPERIENCE\nNo prior AWS experience but I built Python services.",
            "full",
        ),
        (
            "Python",
            "Python development",
            "PROFESSIONAL EXPERIENCE\nJava services, but Python is used.",
            "full",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nStopped using AWS last year.",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nMigrated workloads from AWS to Microsoft Azure.",
            "missing",
        ),
        (
            "AWS",
            "AWS cloud experience",
            "PROFESSIONAL EXPERIENCE\nNo prior AWS experience but I built Python services.",
            "missing",
        ),
    ],
)
def test_negation_and_applied_evidence_do_not_leak_across_clauses(
    skill: str, description: str, resume: str, expected: str
) -> None:
    requirement = _single_requirement(skill, description, resume)
    assert requirement.classification == expected


@pytest.mark.parametrize(
    ("skill", "resume", "expected"),
    [
        (
            "React & Node",
            "PROFESSIONAL EXPERIENCE\nBuilt production apps using React & Node.",
            "full",
        ),
        (
            "C/C++",
            "PROFESSIONAL EXPERIENCE\nBuilt systems using C/C++.",
            "full",
        ),
        (
            "Python/FastAPI",
            "PROFESSIONAL EXPERIENCE\nDeveloped Python and FastAPI applications.",
            "full",
        ),
        (
            "React and Node and TypeScript",
            "PROFESSIONAL EXPERIENCE\nBuilt production apps using React and Node.",
            "partial",
        ),
        (
            "React/Node",
            "PROFESSIONAL EXPERIENCE\nBuilt services with React.",
            "partial",
        ),
        (
            "React or Node",
            "PROFESSIONAL EXPERIENCE\nBuilt production apps using React.",
            "full",
        ),
    ],
)
def test_compound_requirements_preserve_all_terms_and_and_or_mode(
    skill: str, resume: str, expected: str
) -> None:
    requirement = _single_requirement(skill, skill, resume)
    assert requirement.classification == expected, (skill, resume)
