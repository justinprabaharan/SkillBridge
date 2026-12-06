import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import boto3
import pytest

from app.analysis import analyze_documents
from app.ingestion import chunk_text
from app.models import DocumentType
from app.providers import GenerationResult, LLMProvider
from scripts import preflight_synthetic_five_case as preflight


DATASET = Path(__file__).parent / "fixtures" / "synthetic_five_case_grounding.json"
CASES: list[dict[str, Any]] = json.loads(DATASET.read_text(encoding="utf-8"))
CASE_BY_ID = {case["id"]: case for case in CASES}


class DeterministicProvider(LLMProvider):
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.calls = 0

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        self.calls += 1
        assert self.calls == 1
        return GenerationResult(json.dumps(self.response), stop_reason="end_turn")


def _analyze(case_id: str):
    case = CASE_BY_ID[case_id]
    resume_id = f"synthetic-resume-{case_id}"
    job_id = f"synthetic-job-{case_id}"
    chunks = chunk_text(
        [(None, case["resume"])],
        resume_id,
        DocumentType.RESUME,
        owner_id="synthetic-grounding-tests",
        filename=case["resume_filename"],
    )
    model_requirements = []
    for expected in case["requirements"]:
        evidence = expected["evidence"]
        if evidence is None:
            evidence = next(
                chunk.text
                for chunk in chunks
                if chunk.text.strip() and expected["skill"] not in chunk.text
            )
        chunk = next(chunk for chunk in chunks if evidence in chunk.text)
        start = chunk.text.index(evidence)
        model_requirements.append(
            {
                "skill": expected["skill"],
                "normalized_skill": expected["skill"].casefold(),
                "importance": "required",
                "description": expected["description"],
                "classification": "full",
                "evidence": None,
                "explanation": (
                    f"The cited professional work demonstrates {expected['skill']}."
                    if expected["section_type"] == "professional_experience"
                    else f"The cited work demonstrates {expected['skill']}."
                ),
                "evidence_reference": {
                    "source_document_id": resume_id,
                    "chunk_id": chunk.id,
                    "start_offset": start,
                    "end_offset": start + len(evidence),
                    "evidence_type": "direct",
                },
            }
        )
    provider = DeterministicProvider(
        {
            "requirements": model_requirements,
            "resume_recommendations": [],
            "skills_to_develop": [],
        }
    )
    result = analyze_documents(
        provider,
        case["resume"],
        case["job"],
        resume_id,
        job_id,
        evidence_chunks=chunks,
        evidence_owner_id="synthetic-grounding-tests",
        evidence_filename=case["resume_filename"],
        job_filename=case["job_filename"],
    )
    assert provider.calls == 1
    return case, result, chunks, resume_id, job_id


def _assert_case(case_id: str) -> None:
    case, result, chunks, resume_id, job_id = _analyze(case_id)
    assert result.resume_id == resume_id
    assert result.job_id == job_id
    assert result.alignment_score == case["score"]
    assert len(result.requirements) == len(case["requirements"])

    for actual, expected in zip(result.requirements, case["requirements"], strict=True):
        assert actual.skill == expected["skill"]
        assert actual.importance == "required"
        assert actual.classification == expected["classification"]
        assert actual.evidence == expected["evidence"]
        assert actual.explanation == expected["explanation"]
        if expected["evidence"] is None:
            assert actual.evidence_source is None
            assert "no supporting evidence" in actual.explanation.casefold() or (
                "no matching skill evidence" in actual.explanation.casefold()
            )
            assert not any(
                phrase in actual.explanation.casefold()
                for phrase in ("lacks the skill", "cannot perform", "unable to", "does not have")
            )
        else:
            source = actual.evidence_source
            assert source is not None
            selected_chunk = next(
                chunk for chunk in chunks if chunk.id == source.chunk_id
            )
            assert source.document_id == resume_id
            assert source.document_id == selected_chunk.document_id
            assert source.filename == case["resume_filename"]
            assert source.chunk_id == selected_chunk.id
            assert source.section == expected["section"] == selected_chunk.section
            assert source.section_type == expected["section_type"] == selected_chunk.section_type
            assert actual.evidence in selected_chunk.text
            assert selected_chunk.filename == case["resume_filename"]
            if expected["section_type"] != "professional_experience":
                assert actual.classification != "full"


def test_five_case_professional_pair_is_full_with_selected_resume_evidence() -> None:
    _assert_case("professional-pair")


def test_five_case_aws_project_only_is_partial_not_professional_full() -> None:
    _assert_case("aws-project-only")


def test_five_case_skills_only_is_partial_not_work_experience() -> None:
    _assert_case("skills-only")


def test_five_case_python_professional_only_keeps_fastapi_missing() -> None:
    _assert_case("python-professional-only")


def test_five_case_neither_demonstrated_stays_missing_despite_unrelated_citations() -> None:
    _assert_case("neither-demonstrated")


def test_five_case_offline_preflight_reports_exact_scope_and_unchanged_budgets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aws_client = Mock(side_effect=AssertionError("offline preflight must not create an AWS client"))
    aws_session = Mock(side_effect=AssertionError("offline preflight must not create an AWS session"))
    monkeypatch.setattr(boto3, "client", aws_client)
    monkeypatch.setattr(boto3, "Session", aws_session)

    report = preflight.build_preflight_report(CASES)

    assert report["mode"] == "offline-preflight-only"
    assert report["status"] == "BLOCKED"
    assert report["live_execution_enabled"] is False
    assert report["live_execution_authorized"] is False
    assert report["selected_case_ids"] == list(preflight.APPROVED_CASE_IDS)
    assert report["planned_requests"] == {
        "analysis_requests_per_case": 1,
        "analysis_request_count": 5,
        "chat_request_count": 0,
        "retries": 0,
        "stop_after_first_failure": True,
        "maximum_configured_analysis_requests": 3,
    }
    assert report["input_token_estimation"]["maximum_aggregate_tokens"] == 8000
    assert report["input_token_estimation"]["maximum_per_case_tokens"] == 4000
    assert report["output_token_budget"]["maximum_per_analysis_request"] == 1024
    assert report["output_token_budget"]["maximum_aggregate_tokens"] == 3072
    assert report["output_token_budget"]["five_case_worst_case_tokens"] == 5120
    assert report["input_token_estimation"]["exact_model_tokenizer"] is False
    assert report["report_contains_document_text"] is False
    assert report["input_token_estimation"]["estimated_aggregate_tokens"] == 7913
    assert report["input_token_estimation"]["estimated_aggregate_tokens"] <= (
        report["input_token_estimation"]["maximum_aggregate_tokens"]
    )
    assert any("request limit" in blocker for blocker in report["blockers"])
    assert any("aggregate output" in blocker for blocker in report["blockers"])
    aws_client.assert_not_called()
    aws_session.assert_not_called()
    serialized = json.dumps(report)
    assert CASES[0]["resume"] not in serialized
    assert CASES[0]["job"] not in serialized


@pytest.mark.parametrize(
    "case_ids",
    [
        (*preflight.APPROVED_CASE_IDS[:-1], "unexpected-case"),
        (*preflight.APPROVED_CASE_IDS[:-1], preflight.APPROVED_CASE_IDS[0]),
        tuple(reversed(preflight.APPROVED_CASE_IDS)),
    ],
)
def test_five_case_offline_preflight_rejects_unapproved_case_sets(
    case_ids: tuple[str, ...],
) -> None:
    cases = [CASE_BY_ID.get(case_id, {"id": case_id}) for case_id in case_ids]
    with pytest.raises(ValueError, match="exactly the five allowlisted"):
        preflight.build_preflight_report(cases)


def test_five_case_offline_preflight_rejects_per_case_input_over_budget() -> None:
    estimates = {
        case_id: (100, preflight.MAX_INPUT_TOKENS_PER_CASE + 1 if index == 0 else 1)
        for index, case_id in enumerate(preflight.APPROVED_CASE_IDS)
    }

    report = preflight._build_report(CASES, estimates)

    assert report["status"] == "BLOCKED"
    assert any("per-case limit" in blocker for blocker in report["blockers"])


def test_five_case_offline_preflight_rejects_aggregate_input_over_budget() -> None:
    estimates = {
        case_id: (100, 1601)
        for case_id in preflight.APPROVED_CASE_IDS
    }

    report = preflight._build_report(CASES, estimates)

    assert report["status"] == "BLOCKED"
    assert any("aggregate input" in blocker for blocker in report["blockers"])
