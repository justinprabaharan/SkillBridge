import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any


BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_ROOT.parent
DATASET = BACKEND_ROOT / "tests" / "fixtures" / "analysis_evaluation.json"
GOLDEN_DATASET = BACKEND_ROOT / "tests" / "fixtures" / "analysis_golden.json"
PILOT_CASE_IDS = (
    "aws-services-professional",
    "generic-ai-api",
    "bedrock-personal-project",
)
PILOT_MODEL_ID = "amazon.nova-lite-v1:0"
PILOT_REGION = "ap-southeast-2"
PILOT_MAX_INVOCATIONS = 3
PILOT_MAX_INPUT_TOKENS = 8000
PILOT_MAX_INPUT_TOKENS_PER_CASE = 4000
PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION = 1024
PILOT_MAX_OUTPUT_TOKENS = (
    PILOT_MAX_INVOCATIONS * PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION
)
PILOT_INPUT_TOKEN_ESTIMATE_SAFETY_FACTOR = 1.5
PILOT_TIMEOUT_SECONDS = 60
PILOT_ESTIMATED_BUDGET_USD = Decimal("0.02")
PILOT_CONFIRMATION = "APPROVE_BEDROCK_PILOT"
PILOT_COST_RISK_CONFIRMATION = "ACCEPT_ESTIMATED_COST_RISK"
PILOT_PRICING_CHECKED_ON = "2026-12-01"
PILOT_PRICE_PER_MILLION_USD: dict[str, dict[str, tuple[Decimal, Decimal]]] = {
    PILOT_MODEL_ID: {
        PILOT_REGION: (Decimal("0.063"), Decimal("0.252")),
    },
}

sys.path.insert(0, str(BACKEND_ROOT))

from app.analysis import (  # noqa: E402
    AnalysisOutputError,
    SYSTEM_PROMPT,
    analyze_documents,
)
from app.config import Settings, get_settings  # noqa: E402
from app.ingestion import chunk_text  # noqa: E402
from app.models import (  # noqa: E402
    AnalysisResponse,
    Chunk,
    DocumentType,
    ModelAnalysis,
    ScoredRequirement,
)
from app.providers import (  # noqa: E402
    BedrockProvider,
    GenerationResult,
    LLMProvider,
    ProviderError,
)
from app.scoring import WEIGHTS, calculate_alignment  # noqa: E402
from scripts.skill_taxonomy import (  # noqa: E402
    canonical_skill_key,
    evidence_mentions_skill,
)


def _load_cases() -> list[dict[str, Any]]:
    cases = json.loads(DATASET.read_text(encoding="utf-8-sig"))
    if not isinstance(cases, list):
        raise ValueError("Evaluation dataset must be a JSON array.")
    return cases


def _dataset_sha256() -> str:
    return hashlib.sha256(DATASET.read_bytes()).hexdigest()


def _independent_score(requirements: list[dict[str, Any]]) -> float:
    weight_by_importance = {"required": 2.0, "preferred": 1.0}
    value_by_classification = {"full": 1.0, "partial": 0.5, "missing": 0.0}
    total_weight = 0.0
    weighted_match = 0.0
    for requirement in requirements:
        importance = requirement.get("importance", "required")
        classification = requirement["classification"]
        weight = weight_by_importance[importance]
        total_weight += weight
        weighted_match += weight * value_by_classification[classification]
    if total_weight <= 0:
        raise ValueError("Expected requirements must have positive total weight.")
    return round(weighted_match / total_weight * 100, 2)


def _score_case(case: dict[str, Any]) -> dict[str, Any]:
    expected = case["expected"]
    expected_requirements = expected["requirements"]
    independent = _independent_score(expected_requirements)
    app_requirements: list[ScoredRequirement] = []
    for item in expected_requirements:
        importance = item.get("importance", "required")
        classification = item["classification"]
        app_requirements.append(
            ScoredRequirement(
                skill=item["skill"],
                normalized_skill=item["skill"].casefold(),
                importance=importance,
                description=f"Expected evaluation requirement: {item['skill']}",
                classification=classification,
                evidence=None if classification == "missing" else "Synthetic expected evidence",
                explanation="Independent fixture expectation.",
                weight=WEIGHTS[importance],
            )
        )
    application_score = calculate_alignment(app_requirements)
    expected_score = expected["score"]
    passed = (
        independent == expected_score
        and application_score == independent
    )
    return {
        "case_id": case["id"],
        "status": "PASS" if passed else "FAIL",
        "expected_score": expected_score,
        "independent_score": independent,
        "application_score": application_score,
        "note": "Score arithmetic only; this does not evaluate model classifications or evidence quality.",
    }


def _deterministic_report(cases: list[dict[str, Any]]) -> dict[str, Any]:
    case_results = [_score_case(case) for case in cases]
    passed = sum(result["status"] == "PASS" for result in case_results)
    return {
        "mode": "deterministic",
        "status": "PASS" if passed == len(case_results) else "FAIL",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_revision": _git_revision(),
        "git_worktree_dirty": _git_worktree_dirty(),
        "dataset": str(DATASET.relative_to(REPOSITORY_ROOT)),
        "dataset_sha256": _dataset_sha256(),
        "scoring_policy": {
            "weights": WEIGHTS,
            "match_values": {"full": 1.0, "partial": 0.5, "missing": 0.0},
            "rounding": "exact two-decimal match",
        },
        "case_count": len(case_results),
        "score_arithmetic": {
            "passed": passed,
            "executed": len(case_results),
            "pass_rate": round(passed / len(case_results), 4) if case_results else None,
            "denominator": "inventory cases with fixture classifications; arithmetic only",
        },
        "classification_accuracy": None,
        "evidence_quality": "NOT MEASURED: requires actual model output and independent human review.",
        "recommendation_quality": "NOT MEASURED: requires actual model output and independent human review.",
        "cases": case_results,
    }


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())


class _CaptureProvider(LLMProvider):
    def __init__(self, provider: BedrockProvider) -> None:
        self.provider = provider
        self.results: list[GenerationResult] = []
        self.invocations_started = 0

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        self.invocations_started += 1
        result = self.provider.generate(system_prompt, user_prompt)
        self.results.append(result)
        return result


def _analyze(
    provider: LLMProvider,
    resume: str,
    job: str,
    resume_id: str,
    job_id: str,
) -> tuple[AnalysisResponse, list[Chunk]]:
    resume_chunks = chunk_text(
        [(None, resume)],
        resume_id,
        DocumentType.RESUME,
        owner_id="synthetic-evaluation",
    )
    job_chunks = chunk_text(
        [(None, job)],
        job_id,
        DocumentType.JOB,
        owner_id="synthetic-evaluation",
    )
    if not resume_chunks or not job_chunks:
        raise ValueError("Synthetic evaluation input produced no document chunks.")
    return analyze_documents(
        provider,
        "\n".join(chunk.text for chunk in resume_chunks),
        "\n".join(chunk.text for chunk in job_chunks),
        resume_id,
        job_id,
        evidence_sources=[chunk.text for chunk in resume_chunks],
        evidence_chunks=resume_chunks,
        evidence_owner_id="synthetic-evaluation",
    ), resume_chunks


class _GoldenProvider(LLMProvider):
    def __init__(self, response: dict[str, Any] | str) -> None:
        self.response = response

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        if isinstance(self.response, str):
            return GenerationResult(text=self.response, stop_reason="end_turn")
        chunks = json.loads(user_prompt)["resume_chunks"]
        requirements = []
        for item in self.response["requirements"]:
            requirement = dict(item)
            quote = requirement["evidence"]
            if quote is not None:
                matching_chunks = [chunk for chunk in chunks if quote in chunk["text"]]
                if len(matching_chunks) != 1:
                    raise ValueError("Fake response evidence must identify exactly one resume chunk.")
                chunk = matching_chunks[0]
                start = chunk["text"].index(quote)
                requirement["evidence"] = None
                requirement["evidence_reference"] = {
                    "source_document_id": chunk["document_id"],
                    "chunk_id": chunk["chunk_id"],
                    "start_offset": start,
                    "end_offset": start + len(quote),
                    "evidence_type": (
                        "direct" if requirement["classification"] == "full" else "partial"
                    ),
                }
            requirements.append(requirement)
        text = json.dumps({**self.response, "requirements": requirements})
        return GenerationResult(text=text, stop_reason="end_turn")


def _fake_case(case: dict[str, Any], index: int) -> dict[str, Any]:
    expected = case["expected"]
    expected_error = expected.get("error")
    try:
        result, chunks = _analyze(
            _GoldenProvider(case["response"]),
            case["resume"],
            case["job"],
            f"evaluation-resume-{index}",
            f"evaluation-job-{index}",
        )
    except AnalysisOutputError as exc:
        actual_error = exc.diagnostics.json_error_category if exc.diagnostics else str(exc)
        return {
            "case_id": case["id"],
            "scenario": case["scenario"],
            "status": "PASS" if expected_error == actual_error else "FAIL",
            "expected_error": expected_error,
            "actual_error": actual_error,
            "expected_score": expected.get("score"),
            "actual_score": None,
            "score_matches": None,
            "requirements": [
                {
                    "skill": item["skill"],
                    "expected_classification": item["classification"],
                    "actual_classification": None,
                    "classification_matches": False,
                    "expected_evidence": item["evidence"],
                    "actual_evidence": None,
                    "expected_section_type": item["section_type"],
                    "evidence_source": None,
                    "provenance_matches": False,
                }
                for item in expected.get("requirements", [])
            ],
        }

    actual = {_normalize(item.normalized_skill): item for item in result.requirements}
    requirements = []
    for item in expected.get("requirements", []):
        observed = actual.get(_normalize(item["skill"]))
        source = observed.evidence_source if observed is not None else None
        evidence = observed.evidence if observed is not None else None
        source_chunk = next(
            (chunk for chunk in chunks if source is not None and chunk.id == source.chunk_id),
            None,
        )
        provenance_matches = (
            observed is not None
            and evidence == item["evidence"]
            and (
                source is None and item["section_type"] is None
                if item["evidence"] is None
                else source is not None
                and source.document_id == result.resume_id
                and source_chunk is not None
                and source_chunk.document_id == result.resume_id
                and evidence is not None
                and evidence in source_chunk.text
                and source.section_type == item["section_type"]
            )
        )
        requirements.append({
            "skill": item["skill"],
            "expected_classification": item["classification"],
            "actual_classification": observed.classification if observed else None,
            "classification_matches": (
                observed is not None and observed.classification == item["classification"]
            ),
            "expected_evidence": item["evidence"],
            "actual_evidence": evidence,
            "expected_section_type": item["section_type"],
            "evidence_source": source.model_dump() if source is not None else None,
            "provenance_matches": provenance_matches,
        })

    expected_keys = {_normalize(item["skill"]) for item in expected.get("requirements", [])}
    actual_keys = set(actual)
    score_matches = result.alignment_score == expected.get("score")
    passed = (
        expected_error is None
        and len(actual) == len(result.requirements)
        and actual_keys == expected_keys
        and score_matches
        and all(
            item["classification_matches"] and item["provenance_matches"]
            for item in requirements
        )
    )
    return {
        "case_id": case["id"],
        "scenario": case["scenario"],
        "status": "PASS" if passed else "FAIL",
        "expected_error": expected_error,
        "actual_error": None,
        "expected_score": expected.get("score"),
        "actual_score": result.alignment_score,
        "score_matches": score_matches,
        "unexpected_requirements": sorted(actual_keys - expected_keys),
        "unexpected_requirement_details": [
            {"skill": item.skill, "classification": item.classification}
            for item in result.requirements
            if _normalize(item.normalized_skill) not in expected_keys
        ],
        "requirements": requirements,
    }


def _fake_report(cases: list[dict[str, Any]]) -> dict[str, Any]:
    results = [_fake_case(case, index) for index, case in enumerate(cases, start=1)]
    passed = sum(result["status"] == "PASS" for result in results)
    scored = [result for result in results if result["score_matches"] is not None]
    requirements = [item for result in results for item in result["requirements"]]
    return {
        "mode": "fake",
        "status": "PASS" if results and passed == len(results) else "FAIL",
        "dataset": str(GOLDEN_DATASET.relative_to(REPOSITORY_ROOT)).replace("\\", "/"),
        "dataset_sha256": hashlib.sha256(GOLDEN_DATASET.read_bytes()).hexdigest(),
        "case_count": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "score_agreement": {
            "matched": sum(result["score_matches"] for result in scored),
            "scored": len(scored),
        },
        "classification_agreement": {
            "matched": sum(item["classification_matches"] for item in requirements),
            "scored": len(requirements),
        },
        "provenance_agreement": {
            "matched": sum(item["provenance_matches"] for item in requirements),
            "scored": len(requirements),
        },
        "limitations": "Fixed fake responses test application behavior, not LLM quality or injection resistance.",
        "cases": results,
    }


def _resolve_requirements(
    expected_requirements: list[dict[str, Any]],
    actual_requirements: list[Any],
) -> tuple[list[tuple[dict[str, Any], str, Any, str]], dict[str, list[Any]]]:
    """Pair fixture requirements with model requirements on two match tiers.

    Exact normalized label equality is tier one.  A controlled taxonomy alias is
    tier two and is used only when it is unambiguous on both sides: one actual
    requirement and one expected requirement share the canonical key.  Anything
    else stays unmatched, so a naming difference cannot hide a wrong skill.
    """
    exact_groups: dict[str, list[Any]] = {}
    canonical_groups: dict[str, list[Any]] = {}
    for item in actual_requirements:
        exact_groups.setdefault(_normalize(item.normalized_skill), []).append(item)
        canonical_groups.setdefault(
            canonical_skill_key(item.normalized_skill), []
        ).append(item)
    expected_canonical_counts: dict[str, int] = {}
    for item in expected_requirements:
        key = canonical_skill_key(item["skill"])
        expected_canonical_counts[key] = expected_canonical_counts.get(key, 0) + 1
    resolutions: list[tuple[dict[str, Any], str, Any, str]] = []
    for item in expected_requirements:
        exact_candidates = exact_groups.get(_normalize(item["skill"]), [])
        canonical_key = canonical_skill_key(item["skill"])
        canonical_candidates = canonical_groups.get(canonical_key, [])
        observed: Any = None
        basis = "none"
        if len(exact_candidates) == 1:
            observed, basis = exact_candidates[0], "exact"
        elif len(exact_candidates) > 1:
            basis = "ambiguous"
        elif (
            len(canonical_candidates) == 1
            and expected_canonical_counts.get(canonical_key, 0) == 1
        ):
            observed, basis = canonical_candidates[0], "taxonomy"
        elif canonical_candidates:
            basis = "ambiguous"
        resolutions.append((item, canonical_key, observed, basis))
    return resolutions, canonical_groups


def _check_live_case(
    case: dict[str, Any],
    provider: _CaptureProvider,
    index: int,
) -> dict[str, Any]:
    resume_id = f"evaluation-resume-{index}"
    job_id = f"evaluation-job-{index}"
    result, resume_chunks = _analyze(
        provider, case["resume"], case["job"], resume_id, job_id
    )
    expected = case["expected"]
    expected_requirements = expected["requirements"]
    ambiguous = "ambiguity" in case
    resolutions, canonical_groups = _resolve_requirements(
        expected_requirements, result.requirements
    )
    requirement_results: list[dict[str, Any]] = []
    naming_differences: list[dict[str, str]] = []
    classifications_correct = 0
    classifications_scored = 0
    evidence_resolved = 0
    evidence_expected = 0
    evidence_lexically_supported = 0
    provenance_documents_match = 0
    for item, canonical_key, observed, basis in resolutions:
        expected_classification = item["classification"]
        classification_matches = (
            observed is not None and observed.classification == expected_classification
        )
        if not ambiguous:
            classifications_scored += 1
            classifications_correct += int(classification_matches)
        if basis == "taxonomy":
            naming_differences.append(
                {
                    "expected_skill": item["skill"],
                    "actual_skill": observed.skill,
                    "canonical_skill": canonical_key,
                }
            )
        expects_evidence = item.get("evidence") is not None
        quote = observed.evidence if observed is not None else None
        source = observed.evidence_source if observed is not None else None
        quote_resolves = (
            quote is not None
            and any(quote in chunk.text for chunk in resume_chunks)
        )
        document_matches = (
            observed is not None
            and (source.document_id == result.resume_id if source is not None else False)
        )
        if expects_evidence:
            evidence_expected += 1
            evidence_resolved += int(quote_resolves)
            provenance_documents_match += int(document_matches)
            evidence_lexically_supported += int(
                evidence_mentions_skill(quote, item["skill"])
            )
        requirement_results.append(
            {
                "skill": item["skill"],
                "canonical_skill": canonical_key,
                "match_basis": basis,
                "actual_skill": observed.skill if observed is not None else None,
                "expected_classification": expected_classification,
                "actual_classification": (
                    observed.classification if observed is not None else None
                ),
                "classification_matches": (
                    None if ambiguous else classification_matches
                ),
                "expected_evidence": expects_evidence,
                "actual_evidence": quote,
                "actual_explanation": observed.explanation if observed is not None else None,
                "evidence_source_document_matches_resume": document_matches,
                "published_evidence_resolves_to_selected_resume": (
                    observed is not None
                    and (
                        observed.evidence is None
                        if not expects_evidence
                        else quote_resolves
                    )
                ),
                # Lexical support only. Semantic entailment still requires
                # independent human review and is not claimed here.
                "evidence_lexically_supports_requirement": (
                    True
                    if not expects_evidence
                    else observed is not None
                    and evidence_mentions_skill(quote, item["skill"])
                ),
            }
        )

    expected_score = expected["score"]
    expected_keys = {_normalize(item["skill"]) for item in expected_requirements}
    actual_keys = {_normalize(item.normalized_skill) for item in result.requirements}
    expected_canonical_keys = {
        canonical_skill_key(item["skill"]) for item in expected_requirements
    }
    actual_canonical_keys = set(canonical_groups)
    unexpected_requirements = sorted(actual_canonical_keys - expected_canonical_keys)
    score_matches = result.alignment_score == expected_score
    unique_requirements = len(actual_keys) == len(result.requirements)
    canonical_requirements_unique = len(canonical_groups) == len(result.requirements)
    exact_requirement_set_matches = actual_keys == expected_keys
    semantic_requirement_set_matches = actual_canonical_keys == expected_canonical_keys
    resume_recommendation_keys = [_normalize(value) for value in result.resume_recommendations]
    unique_recommendations = len(set(resume_recommendation_keys)) == len(
        resume_recommendation_keys
    )
    development_skill_keys = [
        _normalize(item.skill) for item in result.skills_to_develop
    ]
    development_skills_unique = len(set(development_skill_keys)) == len(
        development_skill_keys
    )
    all_checks = (
        (ambiguous or classifications_correct == classifications_scored)
        and score_matches
        and unique_requirements
        and canonical_requirements_unique
        and semantic_requirement_set_matches
        and unique_recommendations
        and development_skills_unique
        and all(
            check["published_evidence_resolves_to_selected_resume"]
            for check in requirement_results
        )
        and all(
            check["evidence_lexically_supports_requirement"]
            for check in requirement_results
        )
    )
    automated_status = "PASS" if all_checks else "FAIL"
    usage = provider.results[-1] if provider.results else None
    return {
        "case_id": case["id"],
        "status": "REVIEW_REQUIRED" if all_checks else "FAIL",
        "automated_status": automated_status,
        "scenario": case["scenario"],
        "expected_rationale": case["expected_rationale"],
        "expected_recommendation_characteristic": expected["recommendations"],
        "ambiguity": case.get("ambiguity"),
        "expected_score": expected_score,
        "actual_score": result.alignment_score,
        "score_matches": score_matches,
        "requirements_unique": unique_requirements,
        "canonical_requirements_unique": canonical_requirements_unique,
        "requirement_set_matches": exact_requirement_set_matches,
        "exact_requirement_set_matches": exact_requirement_set_matches,
        "semantic_requirement_set_matches": semantic_requirement_set_matches,
        "naming_differences": naming_differences,
        "evidence_lexically_supported": evidence_lexically_supported,
        "evidence_source_documents_matching_resume": provenance_documents_match,
        "unexpected_requirements": unexpected_requirements,
        "unexpected_requirement_details": [
            {
                "skill": item.skill,
                "classification": item.classification,
            }
            for item in result.requirements
            if canonical_skill_key(item.normalized_skill) not in expected_canonical_keys
        ],
        "recommendations_unique_by_normalized_text": unique_recommendations,
        "development_skills_unique": development_skills_unique,
        "recommendation_count": (
            len(result.resume_recommendations) + len(result.skills_to_develop)
        ),
        "duplicate_recommendation_count": (
            len(resume_recommendation_keys) - len(set(resume_recommendation_keys))
            + len(development_skill_keys) - len(set(development_skill_keys))
        ),
        "classification_correct": classifications_correct,
        "classification_scored": classifications_scored,
        "evidence_resolved": evidence_resolved,
        "evidence_expected": evidence_expected,
        "requirements": requirement_results,
        "resume_recommendations": result.resume_recommendations,
        "skills_to_develop": [
            item.model_dump() for item in result.skills_to_develop
        ],
        "recommendation_relevance": "PENDING_INDEPENDENT_HUMAN_REVIEW",
        "evidence_semantic_relevance": "PENDING_INDEPENDENT_HUMAN_REVIEW",
        "explanation_consistency": "PENDING_INDEPENDENT_HUMAN_REVIEW",
        "input_tokens": usage.input_tokens if usage else None,
        "output_tokens": usage.output_tokens if usage else None,
        "output_signature": hashlib.sha256(
            result.model_dump_json().encode("utf-8")
        ).hexdigest(),
    }


def _failed_live_case(case: dict[str, Any], exc: Exception) -> dict[str, Any]:
    ambiguous = "ambiguity" in case
    expected_requirements = case["expected"]["requirements"]
    requirements = [
        {
            "skill": item["skill"],
            "canonical_skill": canonical_skill_key(item["skill"]),
            "match_basis": "none",
            "actual_skill": None,
            "expected_classification": item["classification"],
            "actual_classification": None,
            "classification_matches": None if ambiguous else False,
            "expected_evidence": item.get("evidence") is not None,
            "actual_evidence": None,
            "actual_explanation": None,
            "evidence_source_document_matches_resume": False,
            "published_evidence_resolves_to_selected_resume": False,
            "evidence_lexically_supports_requirement": (
                item.get("evidence") is None
            ),
        }
        for item in expected_requirements
    ]
    return {
        "case_id": case["id"],
        "status": "FAIL",
        "automated_status": "FAIL",
        "scenario": case["scenario"],
        "expected_rationale": case["expected_rationale"],
        "expected_recommendation_characteristic": case["expected"]["recommendations"],
        "ambiguity": case.get("ambiguity"),
        "error_category": (
            str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
        ),
        "analysis_diagnostic": (
            exc.diagnostics.json_error_category
            if isinstance(exc, AnalysisOutputError) and exc.diagnostics is not None
            else None
        ),
        "expected_score": case["expected"]["score"],
        "actual_score": None,
        "score_matches": False,
        "requirements_unique": False,
        "canonical_requirements_unique": False,
        "requirement_set_matches": False,
        "semantic_requirement_set_matches": False,
        "naming_differences": [],
        "evidence_lexically_supported": 0,
        "evidence_source_documents_matching_resume": 0,
        "unexpected_requirements": [],
        "unexpected_requirement_details": [],
        "recommendations_unique_by_normalized_text": False,
        "development_skills_unique": False,
        "recommendation_count": None,
        "duplicate_recommendation_count": None,
        "classification_correct": 0,
        "classification_scored": 0 if ambiguous else len(expected_requirements),
        "evidence_resolved": 0,
        "evidence_expected": sum(
            item.get("evidence") is not None for item in expected_requirements
        ),
        "requirements": requirements,
        "recommendation_relevance": "NOT_REVIEWABLE",
        "evidence_semantic_relevance": "NOT_REVIEWABLE",
        "explanation_consistency": "NOT_REVIEWABLE",
    }


def _score_accuracy_report(case_results: list[dict[str, Any]]) -> dict[str, Any]:
    scored_results = [
        item for item in case_results if item.get("actual_score") is not None
    ]
    correct = sum(bool(item.get("score_matches")) for item in scored_results)
    scored = len(scored_results)
    return {
        "correct": correct,
        "scored": scored,
        "accuracy": correct / scored if scored else None,
        "exact_two_decimal_match": True,
        "denominator": "executed live cases with a reported application score",
    }


def _git_revision() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPOSITORY_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip()


def _git_worktree_dirty() -> bool | None:
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=REPOSITORY_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return bool(result.stdout.strip())


def _live_plan(cases: list[dict[str, Any]], settings: Settings) -> dict[str, Any]:
    schema = ModelAnalysis.model_json_schema()
    case_input_estimates: list[dict[str, Any]] = []
    for index, case in enumerate(cases, start=1):
        resume_id = f"evaluation-resume-{index}"
        chunks = chunk_text(
            [(None, case["resume"])],
            resume_id,
            DocumentType.RESUME,
            owner_id="synthetic-evaluation",
        )
        resume_text = "\n".join(chunk.text for chunk in chunks)
        payload = {
            "schema": schema,
            "resume": resume_text,
            "resume_chunks": [
                {
                    "document_id": chunk.document_id,
                    "chunk_id": chunk.id,
                    "text": chunk.text,
                    "start_offset": 0,
                    "end_offset": len(chunk.text),
                    "offset_coordinate": "chunk-local",
                }
                for chunk in chunks
            ],
            "job_description": case["job"],
        }
        input_bytes = len(
            (
                SYSTEM_PROMPT + json.dumps(payload, ensure_ascii=False)
            ).encode("utf-8")
        )
        estimated_input_tokens = (
            input_bytes * 3 + 7
        ) // 8
        case_input_estimates.append(
            {
                "case_id": case["id"],
                "utf8_input_bytes": input_bytes,
                "estimated_input_tokens": estimated_input_tokens,
            }
        )
    estimated_input_tokens = sum(
        item["estimated_input_tokens"] for item in case_input_estimates
    )
    model_id = (settings.bedrock_model_id or "").strip()
    region = (settings.aws_region or "").strip()
    model_prices = PILOT_PRICE_PER_MILLION_USD.get(model_id, {}).get(region)
    estimated_input_cost = (
        _cost_usd(estimated_input_tokens, 0, model_prices)
        if model_prices is not None
        else None
    )
    estimated_output_cost = (
        _cost_usd(0, PILOT_MAX_OUTPUT_TOKENS, model_prices)
        if model_prices is not None
        else None
    )
    estimated_preflight_cost = (
        estimated_input_cost + estimated_output_cost
        if estimated_input_cost is not None and estimated_output_cost is not None
        else None
    )
    for item in case_input_estimates:
        item["estimated_input_cost_usd"] = (
            float(_cost_usd(item["estimated_input_tokens"], 0, model_prices))
            if model_prices is not None
            else None
        )
        item["maximum_output_tokens"] = PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION
        item["estimated_cost_usd"] = (
            float(
                _cost_usd(
                    item["estimated_input_tokens"],
                    PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION,
                    model_prices,
                )
            )
            if model_prices is not None
            else None
        )
    estimated_worst_case_cost = (
        _cost_usd(
            PILOT_MAX_INPUT_TOKENS,
            PILOT_MAX_OUTPUT_TOKENS,
            model_prices,
        )
        if model_prices is not None
        else None
    )
    return {
        "case_count": len(cases),
        "selected_case_ids": [case["id"] for case in cases],
        "maximum_invocation_count": PILOT_MAX_INVOCATIONS,
        "estimated_input_tokens_by_case": case_input_estimates,
        "estimated_input_tokens": estimated_input_tokens,
        "maximum_input_tokens_per_case": PILOT_MAX_INPUT_TOKENS_PER_CASE,
        "maximum_input_tokens": PILOT_MAX_INPUT_TOKENS,
        "maximum_output_tokens_per_invocation": PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION,
        "maximum_output_tokens_total": PILOT_MAX_OUTPUT_TOKENS,
        "input_token_estimation": {
            "method": "UTF-8 prompt bytes * 3/8, rounded up",
            "safety_factor_over_bytes_divided_by_four": PILOT_INPUT_TOKEN_ESTIMATE_SAFETY_FACTOR,
            "exact_model_tokenizer": False,
            "limitation": (
                "Conservative heuristic only; no verified local Nova Lite tokenizer "
                "is used, so actual input tokens and charges may be higher."
            ),
        },
        "timeout_seconds_per_connect_and_read": PILOT_TIMEOUT_SECONDS,
        "maximum_sdk_attempts_per_invocation": 1,
        "retry_policy": "No retry; stop after the first failed case.",
        "input_price_usd_per_million_tokens": (
            float(model_prices[0]) if model_prices is not None else None
        ),
        "output_price_usd_per_million_tokens": (
            float(model_prices[1]) if model_prices is not None else None
        ),
        "estimated_input_cost_usd": (
            float(estimated_input_cost) if estimated_input_cost is not None else None
        ),
        "estimated_output_cost_usd": (
            float(estimated_output_cost) if estimated_output_cost is not None else None
        ),
        "estimated_preflight_cost_usd": (
            float(estimated_preflight_cost)
            if estimated_preflight_cost is not None
            else None
        ),
        "estimated_worst_case_cost_usd": (
            float(estimated_worst_case_cost)
            if estimated_worst_case_cost is not None
            else None
        ),
        "estimated_budget_usd": float(PILOT_ESTIMATED_BUDGET_USD),
        "pricing_checked_on": PILOT_PRICING_CHECKED_ON,
        "cost_estimate_reason": (
            "The preflight estimate applies the published standard on-demand "
            "in-Region prices to conservative input estimates and maximum output "
            "tokens. The token-budget worst case assumes the configured token "
            "limits are not exceeded."
            if estimated_worst_case_cost is not None
            else "No reviewed standard on-demand price is available for the configured model and region."
        ),
        "cost_is_hard_cap": False,
    }


def _cost_usd(
    input_tokens: int,
    output_tokens: int,
    prices: tuple[Decimal, Decimal] | None,
) -> Decimal | None:
    if prices is None:
        return None
    input_price, output_price = prices
    return (
        Decimal(input_tokens) * input_price
        + Decimal(output_tokens) * output_price
    ) / Decimal(1_000_000)


def _pilot_cases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cases_by_id = {case["id"]: case for case in cases}
    missing = [case_id for case_id in PILOT_CASE_IDS if case_id not in cases_by_id]
    if missing:
        raise ValueError(f"Pilot cases are missing from the evaluation dataset: {missing}")
    return [cases_by_id[case_id] for case_id in PILOT_CASE_IDS]


def _bedrock_report(
    cases: list[dict[str, Any]],
    *,
    execute_live: bool = False,
    confirmation: str | None = None,
    cost_risk_acceptance: str | None = None,
    approved_model_id: str | None = None,
    approved_region: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    cases = _pilot_cases(cases)
    plan = _live_plan(cases, settings)
    model_id = (settings.bedrock_model_id or "").strip()
    region = (settings.aws_region or "").strip()
    report: dict[str, Any] = {
        "mode": "bedrock-dependent",
        "status": "NOT_RUN",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_revision": _git_revision(),
        "git_worktree_dirty": _git_worktree_dirty(),
        "dataset_sha256": _dataset_sha256(),
        "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
        "provider": settings.llm_provider,
        "model_id": model_id or None,
        "region": region or None,
        "temperature": settings.bedrock_temperature,
        "max_output_tokens_per_call": PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION,
        "estimated_cost_is_hard_cap": False,
        "live_execution_readiness": (
            "BLOCKED_PENDING_OWNER_COST_RISK_ACCEPTANCE"
            if cost_risk_acceptance != PILOT_COST_RISK_CONFIRMATION
            else "COST_RISK_ACCEPTED; OTHER_APPROVALS_AND_PREFLIGHT_REQUIRED"
        ),
        "plan": plan,
        "preflight_blockers": [],
        "owner_review_required_before_live": [
            *(
                ["Supply the separate live-execution cost-risk gate; the USD $0.02 owner decision is recorded but not execution authorization."]
                if cost_risk_acceptance != PILOT_COST_RISK_CONFIRMATION
                else []
            ),
            "Confirm account model access, model terms, and quota.",
            "Re-verify current pricing and the approved Region/data-residency decision.",
            "Confirm least-privilege IAM permission and an approved short-lived credential source.",
            "Review Bedrock invocation logging and output retention settings.",
        ],
        "credential_check": "NOT_PERFORMED_IN_PLAN_MODE",
        "cases_executed": 0,
        "invocations": {
            "attempted": 0,
            "completed": 0,
            "maximum": PILOT_MAX_INVOCATIONS,
        },
        "cases": [],
    }
    blockers: list[str] = []
    if settings.llm_provider != "bedrock":
        blockers.append("LLM_PROVIDER must be set to bedrock; mock fallback is not permitted.")
    if not region:
        blockers.append("AWS_REGION is not configured.")
    elif region != PILOT_REGION:
        blockers.append(f"AWS_REGION must match the approved pilot region {PILOT_REGION}.")
    if not model_id:
        blockers.append("BEDROCK_MODEL_ID is not configured.")
    elif model_id != PILOT_MODEL_ID:
        blockers.append(
            f"BEDROCK_MODEL_ID must match the approved pilot model {PILOT_MODEL_ID}."
        )
    for estimate in plan["estimated_input_tokens_by_case"]:
        if estimate["estimated_input_tokens"] > PILOT_MAX_INPUT_TOKENS_PER_CASE:
            blockers.append(
                f"Estimated input tokens for case {estimate['case_id']} exceed "
                "the per-case input budget."
            )
    if plan["estimated_input_tokens"] > PILOT_MAX_INPUT_TOKENS:
        blockers.append("Estimated input tokens exceed the pilot input budget.")
    if plan["case_count"] > PILOT_MAX_INVOCATIONS:
        blockers.append("Selected cases exceed the pilot invocation budget.")
    if plan["estimated_worst_case_cost_usd"] is None:
        blockers.append("No reviewed model/region price is available for a cost estimate.")
    elif (
        Decimal(str(plan["estimated_worst_case_cost_usd"]))
        > PILOT_ESTIMATED_BUDGET_USD
    ):
        blockers.append("Estimated worst-case cost exceeds the pilot cost ceiling.")
    if (
        plan["estimated_preflight_cost_usd"] is not None
        and Decimal(str(plan["estimated_preflight_cost_usd"]))
        > PILOT_ESTIMATED_BUDGET_USD
    ):
        blockers.append("Estimated preflight cost exceeds the pilot cost ceiling.")

    import boto3

    from botocore.exceptions import BotoCoreError

    approval_blockers: list[str] = []
    if execute_live:
        if confirmation != PILOT_CONFIRMATION:
            approval_blockers.append(
                f"Execution requires --confirmation {PILOT_CONFIRMATION}."
            )
        if cost_risk_acceptance != PILOT_COST_RISK_CONFIRMATION:
            approval_blockers.append(
                "The estimated $0.02 budget is not a hard billing cap; explicit "
                f"--cost-risk-acceptance {PILOT_COST_RISK_CONFIRMATION} is required."
            )
        if approved_model_id != model_id:
            approval_blockers.append(
                "--approved-model-id must exactly match BEDROCK_MODEL_ID."
            )
        if approved_region != region:
            approval_blockers.append(
                "--approved-region must exactly match AWS_REGION."
            )
        blockers.extend(approval_blockers)
        report["credential_check"] = "NOT_PERFORMED_BLOCKED_BEFORE_CREDENTIAL_CHECK"

    report["approval_requirements"] = {
        "execute_live_flag": execute_live,
        "confirmation_matches": confirmation == PILOT_CONFIRMATION,
        "cost_risk_accepted": (
            cost_risk_acceptance == PILOT_COST_RISK_CONFIRMATION
        ),
        "approved_model_matches": bool(model_id and approved_model_id == model_id),
        "approved_region_matches": bool(region and approved_region == region),
    }

    if not execute_live:
        report["credential_check"] = "NOT_PERFORMED_IN_PLAN_MODE"
    elif not blockers:
        try:
            credentials = boto3.Session().get_credentials()
            credentials_found = credentials is not None
            report["credential_source"] = (
                credentials.method if credentials is not None else None
            )
        except (BotoCoreError, OSError, ValueError) as exc:
            credentials_found = False
            report["credential_resolution_error"] = type(exc).__name__
        report["credential_provider_found"] = credentials_found
        report["credential_check"] = "AVAILABLE" if credentials_found else "MISSING"
        if not credentials_found:
            blockers.append("No AWS credential provider returned credentials.")
    report["preflight_blockers"] = blockers
    if blockers:
        report["status"] = "BLOCKED"
        report["blockers"] = blockers
        return report

    if not execute_live:
        report["status"] = "PLAN_ONLY"
        return report

    provider = _CaptureProvider(
        BedrockProvider(
            settings,
            max_attempts=1,
            timeout_seconds=PILOT_TIMEOUT_SECONDS,
            max_output_tokens=PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION,
        )
    )
    prices = PILOT_PRICE_PER_MILLION_USD[model_id][region]
    case_results = []
    for index, case in enumerate(cases, start=1):
        if provider.invocations_started >= PILOT_MAX_INVOCATIONS:
            report["runtime_budget_guard_tripped"] = "Invocation limit reached."
            break
        try:
            case_result = _check_live_case(case, provider, index)
            case_results.append(case_result)
        except (AnalysisOutputError, ProviderError, ValueError) as exc:
            case_results.append(_failed_live_case(case, exc))
            break
        latest = provider.results[-1]
        observed_input = sum(
            result.input_tokens for result in provider.results
            if result.input_tokens is not None
        )
        observed_output = sum(
            result.output_tokens for result in provider.results
            if result.output_tokens is not None
        )
        if latest.input_tokens is None or latest.output_tokens is None:
            report["budget_enforcement_status"] = "UNVERIFIABLE_USAGE_MISSING"
            break
        if (
            observed_input > PILOT_MAX_INPUT_TOKENS
            or latest.input_tokens > PILOT_MAX_INPUT_TOKENS_PER_CASE
            or latest.output_tokens > PILOT_MAX_OUTPUT_TOKENS_PER_INVOCATION
            or observed_output > PILOT_MAX_OUTPUT_TOKENS
        ):
            report["budget_enforcement_status"] = "ACTUAL_USAGE_EXCEEDED_BUDGET"
            break
        observed_cost = _cost_usd(observed_input, observed_output, prices)
        if (
            observed_cost is not None
            and observed_cost > PILOT_ESTIMATED_BUDGET_USD
        ):
            report["budget_enforcement_status"] = "ACTUAL_COST_EXCEEDED_BUDGET"
            break

    report["cases"] = case_results
    report["cases_executed"] = len(case_results)
    report["unattempted_case_ids"] = [
        case["id"] for case in cases[len(case_results):]
    ]
    report["invocations"] = {
        "attempted": provider.invocations_started,
        "completed": len(provider.results),
        "maximum": PILOT_MAX_INVOCATIONS,
    }
    passed = sum(item["automated_status"] == "PASS" for item in case_results)
    failed = sum(item["automated_status"] == "FAIL" for item in case_results)
    report["automated_case_checks"] = {
        "passed": passed,
        "failed": failed,
        "executed": len(case_results),
        "pass_rate": round(passed / len(case_results), 4) if case_results else None,
        "denominator": "all executed cases; automated checks only",
    }
    report["score_accuracy"] = _score_accuracy_report(case_results)
    report["fully_reviewed_case_pass_rate"] = None
    report["fully_reviewed_case_pass_rate_reason"] = (
        "Independent evidence-relevance and recommendation review is pending."
    )
    report["repeated_analysis_consistency"] = "NOT_INCLUDED_IN_INITIAL_PILOT"
    report["multiple_resume_isolation"] = "NOT_INCLUDED_IN_INITIAL_PILOT"
    exact_matches = sum(
        1
        for item in case_results
        for requirement in item.get("requirements", [])
        if requirement.get("match_basis") == "exact"
    )
    taxonomy_matches = sum(
        1
        for item in case_results
        for requirement in item.get("requirements", [])
        if requirement.get("match_basis") == "taxonomy"
    )
    ambiguous_matches = sum(
        1
        for item in case_results
        for requirement in item.get("requirements", [])
        if requirement.get("match_basis") == "ambiguous"
    )
    report["requirement_name_agreement"] = {
        "exact_matches": exact_matches,
        "taxonomy_matches": taxonomy_matches,
        "ambiguous_unmatched": ambiguous_matches,
        "scored": sum(
            len(item.get("requirements", [])) for item in case_results
        ),
        "naming_differences": [
            difference
            for item in case_results
            for difference in item.get("naming_differences", [])
        ],
        "policy": (
            "Tier 1 is exact normalized label equality. Tier 2 resolves a reviewed "
            "taxonomy alias only when exactly one model requirement and one fixture "
            "requirement share the canonical key; ambiguous aliases never match. "
            "Classifications, scores, and evidence are never relaxed by this policy."
        ),
    }
    report["classification"] = {
        "correct": sum(item.get("classification_correct", 0) for item in case_results),
        "scored": sum(item.get("classification_scored", 0) for item in case_results),
        "ambiguous_cases_excluded": sum("ambiguity" in case for case in cases),
    }
    all_usage_reported = (
        len(provider.results) == provider.invocations_started
        and all(
            result.input_tokens is not None and result.output_tokens is not None
            for result in provider.results
        )
    )
    known_input_values = [
        result.input_tokens for result in provider.results
        if result.input_tokens is not None
    ]
    known_output_values = [
        result.output_tokens for result in provider.results
        if result.output_tokens is not None
    ]
    total_input = sum(known_input_values)
    total_output = sum(known_output_values)
    actual_cost = (
        _cost_usd(total_input, total_output, prices)
        if all_usage_reported and prices is not None
        else None
    )
    report["token_usage"] = {
        "input_tokens": total_input if all_usage_reported else None,
        "output_tokens": total_output if all_usage_reported else None,
        "known_input_tokens": total_input if known_input_values else None,
        "known_output_tokens": total_output if known_output_values else None,
        "unknown_usage_invocations": sum(
            result.input_tokens is None or result.output_tokens is None
            for result in provider.results
        ) + (provider.invocations_started - len(provider.results)),
        "complete": all_usage_reported,
        "actual_cost_usd": float(actual_cost) if actual_cost is not None else None,
        "cost_unavailable_reason": (
            None
            if actual_cost is not None
            else "A failed invocation or missing Bedrock usage metadata prevents a complete cost calculation."
        ),
    }
    if "budget_enforcement_status" not in report:
        report["budget_enforcement_status"] = (
            "WITHIN_BUDGET"
            if all_usage_reported
            and provider.invocations_started == len(cases)
            else "INCOMPLETE_RUN"
        )
    confusion = {
        expected: {actual: 0 for actual in ("full", "partial", "missing", "omitted")}
        for expected in ("full", "partial", "missing", "not_expected")
    }
    true_positives = false_positives = false_negatives = 0
    for case_result in case_results:
        if case_result.get("ambiguity"):
            continue
        for requirement in case_result.get("requirements", []):
            expected = requirement["expected_classification"]
            actual = requirement["actual_classification"] or "omitted"
            confusion[expected][actual] += 1
            expected_positive = expected in {"full", "partial"}
            actual_positive = actual in {"full", "partial"}
            if expected_positive and actual_positive:
                true_positives += 1
            elif not expected_positive and actual_positive:
                false_positives += 1
            elif expected_positive and not actual_positive:
                false_negatives += 1
        for skill in case_result.get("unexpected_requirements", []):
            requirement = next(
                item for item in case_result.get("unexpected_requirement_details", [])
                if _normalize(item["skill"]) == skill
            )
            actual = requirement["classification"] or "omitted"
            confusion["not_expected"][actual] += 1
            if actual in {"full", "partial"}:
                false_positives += 1
    false_positive_demonstrated = sum(
        1
        for case_result in case_results
        if not case_result.get("ambiguity")
        for requirement in case_result.get("requirements", [])
        if requirement["expected_classification"] == "missing"
        and requirement["actual_classification"] == "full"
    ) + sum(
        1
        for case_result in case_results
        if not case_result.get("ambiguity")
        for requirement in case_result.get("unexpected_requirement_details", [])
        if requirement["classification"] == "full"
    )
    predicted_positives = true_positives + false_positives
    expected_positives = true_positives + false_negatives
    report["classification"]["confusion_matrix"] = confusion
    report["classification"]["false_positives"] = false_positives
    report["classification"]["false_positive_demonstrated"] = (
        false_positive_demonstrated
    )
    report["classification"]["false_negatives"] = false_negatives
    report["classification"]["precision"] = (
        true_positives / predicted_positives if predicted_positives else None
    )
    report["classification"]["recall"] = (
        true_positives / expected_positives if expected_positives else None
    )
    report["evidence_relevance"] = "PENDING_INDEPENDENT_HUMAN_REVIEW"
    evidence_resolved = sum(
        item.get("evidence_resolved", 0) for item in case_results
    )
    evidence_expected = sum(
        item.get("evidence_expected", 0) for item in case_results
    )
    report["evidence_provenance_and_quotation"] = {
        "resolved_to_selected_canonical_chunk": evidence_resolved,
        "expected_non_missing_evidence_items": evidence_expected,
        "accuracy": (
            evidence_resolved / evidence_expected if evidence_expected else None
        ),
        "source_documents_matching_selected_resume": sum(
            item.get("evidence_source_documents_matching_resume", 0)
            for item in case_results
        ),
        "quote_lexically_mentions_requirement": sum(
            item.get("evidence_lexically_supported", 0) for item in case_results
        ),
        "lexical_support_accuracy": (
            sum(item.get("evidence_lexically_supported", 0) for item in case_results)
            / evidence_expected
            if evidence_expected
            else None
        ),
        "lexical_support_scope": (
            "Deterministic token/synonym containment check only; it cannot prove "
            "that a quote semantically entails the classification."
        ),
        "semantic_relevance": "NOT MEASURED: independent human review required.",
    }
    recommendation_count = sum(
        item.get("recommendation_count") or 0 for item in case_results
    )
    duplicate_recommendation_count = sum(
        item.get("duplicate_recommendation_count") or 0 for item in case_results
    )
    report["duplicate_recommendation_rate"] = {
        "duplicates": duplicate_recommendation_count,
        "recommendations": recommendation_count,
        "rate": (
            duplicate_recommendation_count / recommendation_count
            if recommendation_count
            else None
        ),
        "scope": "exact normalized text and repeated development-skill names only",
    }
    report["recommendation_quality"] = "PENDING_INDEPENDENT_HUMAN_REVIEW"
    report["automated_status"] = (
        "PASS"
        if failed == 0
        and len(case_results) == len(cases)
        and report["budget_enforcement_status"] == "WITHIN_BUDGET"
        else "FAIL"
    )
    report["status"] = (
        "REVIEW_REQUIRED"
        if report["automated_status"] == "PASS"
        else "FAIL"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the synthetic SkillBridge evaluation.")
    parser.add_argument(
        "--mode",
        choices=("deterministic", "bedrock", "fake"),
        default="deterministic",
    )
    parser.add_argument(
        "--execute-live",
        action="store_true",
        help="Run the bounded pilot. Planning remains non-executing without this flag.",
    )
    parser.add_argument(
        "--confirmation",
        help=f"Separate owner confirmation; must equal {PILOT_CONFIRMATION}.",
    )
    parser.add_argument(
        "--cost-risk-acceptance",
        help=(
            "Separate acceptance that $0.02 is an estimate, not a hard AWS billing cap; "
            f"must equal {PILOT_COST_RISK_CONFIRMATION}."
        ),
    )
    parser.add_argument("--approved-model-id", help="Owner-approved model ID; must match BEDROCK_MODEL_ID.")
    parser.add_argument("--approved-region", help="Owner-approved AWS region; must match AWS_REGION.")
    parser.add_argument("--output", type=Path, help="Optional path for the JSON report.")
    args = parser.parse_args(argv)
    if args.mode != "bedrock" and (
        args.execute_live
        or args.confirmation
        or args.cost_risk_acceptance
        or args.approved_model_id
        or args.approved_region
    ):
        parser.error("Live-execution arguments are valid only with --mode bedrock.")

    if args.mode == "fake":
        cases = json.loads(GOLDEN_DATASET.read_text(encoding="utf-8-sig"))
        if not isinstance(cases, list):
            raise ValueError("Golden evaluation dataset must be a JSON array.")
        report = _fake_report(cases)
    elif args.mode == "deterministic":
        report = _deterministic_report(_load_cases())
    else:
        report = _bedrock_report(
            _load_cases(),
            execute_live=args.execute_live,
            confirmation=args.confirmation,
            cost_risk_acceptance=args.cost_risk_acceptance,
            approved_model_id=args.approved_model_id,
            approved_region=args.approved_region,
        )
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["status"] in {"PASS", "PLAN_ONLY"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
