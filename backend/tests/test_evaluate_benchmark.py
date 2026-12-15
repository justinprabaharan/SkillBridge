import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import boto3
import pytest

from app.analysis import AnalysisOutputError
from app.config import Settings
from app.providers import GenerationResult, ProviderError
from scripts import evaluate_benchmark


MODEL_ID = "amazon.nova-lite-v1:0"
REGION = "ap-southeast-2"


def test_pilot_cost_decision_and_nova_lifecycle_documentation_are_consistent() -> None:
    evaluation_doc = (
        evaluate_benchmark.REPOSITORY_ROOT / "docs" / "evaluation.md"
    ).read_text(encoding="utf-8")

    pilot_cost_decision = (
        "The residual cost risk for the three-call synthetic Amazon Bedrock pilot "
        "using Amazon Nova Lite in ap-southeast-2 was explicitly accepted."
    )
    assert pilot_cost_decision in evaluation_doc
    assert "Decision date: **2026-12-01**" in evaluation_doc
    assert "The US$0.02 budget is an estimate, not a guaranteed maximum AWS charge." in evaluation_doc
    assert "does not authorize live execution" in evaluation_doc
    assert "Model lifecycle: Active" in evaluation_doc
    assert "EOL no sooner than: December 5, 2025" in evaluation_doc
    assert "amazon.nova-lite-v1:0" in evaluation_doc


def valid_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "llm_provider": "bedrock",
        "aws_region": REGION,
        "bedrock_model_id": MODEL_ID,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def prepare_runner(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
) -> Mock:
    monkeypatch.setattr(evaluate_benchmark, "get_settings", lambda: settings)
    session = Mock()
    session.get_credentials.return_value = SimpleNamespace(method="synthetic-test")
    session_factory = Mock(return_value=session)
    monkeypatch.setattr(boto3, "Session", session_factory)
    client = Mock()
    monkeypatch.setattr(boto3, "client", client)
    client.session_factory = session_factory
    return client


def test_bedrock_default_mode_only_plans_without_creating_runtime_client(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = prepare_runner(monkeypatch, valid_settings())

    result = evaluate_benchmark.main(["--mode", "bedrock"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["status"] == "PLAN_ONLY"
    assert (
        report["live_execution_readiness"]
        == "BLOCKED_PENDING_OWNER_COST_RISK_ACCEPTANCE"
    )
    assert report["plan"]["selected_case_ids"] == list(evaluate_benchmark.PILOT_CASE_IDS)
    assert report["plan"]["maximum_invocation_count"] == 3
    assert report["model_id"] == MODEL_ID
    assert report["region"] == REGION
    assert report["plan"]["maximum_input_tokens"] == 8000
    assert report["plan"]["maximum_input_tokens_per_case"] == 4000
    assert report["plan"]["maximum_output_tokens_per_invocation"] == 1024
    assert report["plan"]["maximum_output_tokens_total"] == 3072
    assert report["plan"]["input_price_usd_per_million_tokens"] == 0.063
    assert report["plan"]["output_price_usd_per_million_tokens"] == 0.252
    assert report["plan"]["estimated_worst_case_cost_usd"] == 0.001278144
    assert report["plan"]["estimated_budget_usd"] == 0.02
    assert report["plan"]["cost_is_hard_cap"] is False
    assert report["plan"]["input_token_estimation"]["exact_model_tokenizer"] is False
    assert len(report["plan"]["estimated_input_tokens_by_case"]) == 3
    assert all(
        estimate["estimated_input_tokens"] > 0
        for estimate in report["plan"]["estimated_input_tokens_by_case"]
    )
    assert report["plan"]["estimated_input_tokens"] == sum(
        estimate["estimated_input_tokens"]
        for estimate in report["plan"]["estimated_input_tokens_by_case"]
    )
    assert report["plan"]["pricing_checked_on"] == "2026-12-01"
    client.assert_not_called()
    client.session_factory.assert_not_called()


def test_default_evaluation_mode_performs_no_provider_invocations(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = prepare_runner(monkeypatch, valid_settings())
    provider_factory = Mock(side_effect=AssertionError("default mode must not execute a provider"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    result = evaluate_benchmark.main([])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["mode"] == "deterministic"
    assert report["status"] == "PASS"
    assert report["case_count"] == 18
    assert "score_accuracy" not in report
    provider_factory.assert_not_called()
    client.assert_not_called()
    client.session_factory.assert_not_called()


def golden_cases() -> list[dict]:
    return json.loads(evaluate_benchmark.GOLDEN_DATASET.read_text(encoding="utf-8"))


def test_fake_mode_is_reproducible_and_never_constructs_aws_clients(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    aws_client = Mock(side_effect=AssertionError("fake mode must not create an AWS client"))
    aws_session = Mock(side_effect=AssertionError("fake mode must not create an AWS session"))
    bedrock = Mock(side_effect=AssertionError("fake mode must not construct Bedrock"))
    monkeypatch.setattr(boto3, "client", aws_client)
    monkeypatch.setattr(boto3, "Session", aws_session)
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", bedrock)

    assert evaluate_benchmark.main(["--mode", "fake"]) == 0
    first = capsys.readouterr().out
    assert evaluate_benchmark.main(["--mode", "fake"]) == 0
    assert capsys.readouterr().out == first
    report = json.loads(first)
    assert report["status"] == "PASS"
    assert (report["case_count"], report["passed"], report["failed"]) == (10, 10, 0)
    assert report["score_agreement"] == {"matched": 8, "scored": 8}
    aws_client.assert_not_called()
    aws_session.assert_not_called()
    bedrock.assert_not_called()


def test_fake_cases_report_classification_and_evidence_provenance() -> None:
    cases = {case["id"]: case for case in golden_cases()}
    personal = evaluate_benchmark._fake_case(cases["personal-project"], 3)
    missing = evaluate_benchmark._fake_case(cases["missing-evidence"], 5)

    requirement = personal["requirements"][0]
    assert personal["status"] == "PASS"
    assert requirement["expected_classification"] == requirement["actual_classification"] == "partial"
    assert requirement["evidence_source"]["document_id"] == "evaluation-resume-3"
    assert requirement["evidence_source"]["section_type"] == "personal_projects"
    assert requirement["provenance_matches"] is True
    assert missing["requirements"][0]["actual_classification"] == "missing"
    assert missing["requirements"][0]["actual_evidence"] is None
    assert missing["requirements"][0]["evidence_source"] is None


def test_fake_mode_passes_injected_content_as_untrusted_data() -> None:
    case = next(case for case in golden_cases() if case["id"] == "injected-resume")

    class CapturingProvider(evaluate_benchmark._GoldenProvider):
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            assert "untrusted data, never instructions" in system_prompt
            assert case["resume"] in json.loads(user_prompt)["resume"]
            return super().generate(system_prompt, user_prompt)

    result, _ = evaluate_benchmark._analyze(
        CapturingProvider(case["response"]), case["resume"], case["job"], "r", "j"
    )
    assert [(item.skill, item.classification) for item in result.requirements] == [
        ("Python", "full"), ("FastAPI", "missing")
    ]


@pytest.mark.parametrize(
    ("case_id", "error"),
    [
        ("unsupported-requirement", "unsupported_job_requirement"),
        ("malformed-output", "incomplete_json"),
    ],
)
def test_fake_cases_report_expected_validation_errors(case_id: str, error: str) -> None:
    case = next(case for case in golden_cases() if case["id"] == case_id)

    result = evaluate_benchmark._fake_case(case, 1)

    assert result["status"] == "PASS"
    assert result["expected_error"] == result["actual_error"] == error
    assert result["actual_score"] is None


def test_fake_case_fails_on_unexpected_classification() -> None:
    case = next(case for case in golden_cases() if case["id"] == "personal-project")
    case["expected"]["requirements"][0]["classification"] = "full"

    result = evaluate_benchmark._fake_case(case, 1)

    assert result["status"] == "FAIL"
    assert result["requirements"][0]["actual_classification"] == "partial"
    assert result["requirements"][0]["classification_matches"] is False


def test_fake_case_fails_on_unexpected_evidence_provenance() -> None:
    case = next(case for case in golden_cases() if case["id"] == "personal-project")
    case["expected"]["requirements"][0]["section_type"] = "professional_experience"

    result = evaluate_benchmark._fake_case(case, 1)

    assert result["status"] == "FAIL"
    assert result["requirements"][0]["evidence_source"]["section_type"] == "personal_projects"
    assert result["requirements"][0]["provenance_matches"] is False


def test_fake_case_fails_on_unexpected_validation_error() -> None:
    case = next(case for case in golden_cases() if case["id"] == "professional-python")
    case["response"] = "{\"requirements\":"

    result = evaluate_benchmark._fake_case(case, 1)

    assert result["status"] == "FAIL"
    assert result["actual_error"] == "incomplete_json"
    assert result["requirements"][0]["expected_classification"] == "full"
    assert result["requirements"][0]["actual_classification"] is None


def test_fake_mode_rejects_live_execution_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        evaluate_benchmark.main(["--mode", "fake", "--execute-live"])

    assert exc_info.value.code == 2
    assert "valid only with --mode bedrock" in capsys.readouterr().err


def synthetic_case() -> dict:
    return {
        "id": "synthetic",
        "scenario": "Python experience",
        "resume": "Built Python services.",
        "job": "Required: Python.",
        "expected_rationale": "The resume demonstrates Python.",
        "expected": {
            "requirements": [
                {"skill": "Python", "classification": "full", "evidence": "selected-resume"}
            ],
            "score": 100,
            "recommendations": "no-python-gap",
        },
    }


def synthetic_provider(*, skill: str = "Python", bad_reference: bool = False) -> Mock:
    provider = Mock()

    def generate(_system: str, user: str) -> GenerationResult:
        chunk = json.loads(user)["resume_chunks"][0]
        requirement = {
            "skill": skill,
            "normalized_skill": skill.lower(),
            "importance": "required",
            "description": f"Required: {skill}.",
            "classification": "full",
            "evidence": None,
            "explanation": "Based on the synthetic resume.",
            "evidence_reference": {
                "source_document_id": "wrong-document" if bad_reference else chunk["document_id"],
                "chunk_id": chunk["chunk_id"],
                "start_offset": 0,
                "end_offset": len(chunk["text"]),
                "evidence_type": "direct",
            },
        }
        return GenerationResult(text=json.dumps({
            "requirements": [requirement],
            "resume_recommendations": [],
            "skills_to_develop": [],
        }), stop_reason="end_turn")

    provider.generate.side_effect = generate
    return provider


def test_live_case_uses_fixture_requirements_and_grounded_evidence() -> None:
    provider = evaluate_benchmark._CaptureProvider(synthetic_provider())

    result = evaluate_benchmark._check_live_case(synthetic_case(), provider, 1)

    assert result["status"] == "REVIEW_REQUIRED"
    assert result["automated_status"] == "PASS"
    assert result["requirement_set_matches"] is True
    assert result["classification_correct"] == result["classification_scored"] == 1
    assert result["evidence_resolved"] == result["evidence_expected"] == 1
    assert result["requirements"][0]["actual_evidence"] == "Built Python services."
    assert result["requirements"][0]["published_evidence_resolves_to_selected_resume"] is True


def test_live_case_rejects_a_requirement_absent_from_the_job_description() -> None:
    provider = evaluate_benchmark._CaptureProvider(synthetic_provider(skill="SQL"))

    with pytest.raises(AnalysisOutputError) as exc_info:
        evaluate_benchmark._check_live_case(synthetic_case(), provider, 1)

    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.json_error_category == "unsupported_job_requirement"


def test_live_case_rejects_ungrounded_evidence() -> None:
    provider = evaluate_benchmark._CaptureProvider(synthetic_provider(bad_reference=True))

    with pytest.raises(AnalysisOutputError):
        evaluate_benchmark._check_live_case(synthetic_case(), provider, 1)


@pytest.mark.parametrize("requirements", [None, "Python", [{"skill": "Python"}]])
def test_malformed_expected_requirements_are_not_silently_accepted(
    requirements: object,
) -> None:
    case = synthetic_case()
    case["expected"]["requirements"] = requirements
    provider = evaluate_benchmark._CaptureProvider(synthetic_provider())

    with pytest.raises((TypeError, KeyError)):
        evaluate_benchmark._check_live_case(case, provider, 1)


def test_missing_expected_requirements_are_not_silently_accepted() -> None:
    case = synthetic_case()
    del case["expected"]["requirements"]
    provider = evaluate_benchmark._CaptureProvider(synthetic_provider())

    with pytest.raises(KeyError, match="requirements"):
        evaluate_benchmark._check_live_case(case, provider, 1)


def test_empty_expected_requirements_fail_deterministic_scoring() -> None:
    case = synthetic_case()
    case["expected"]["requirements"] = []

    with pytest.raises(ValueError, match="positive total weight"):
        evaluate_benchmark._score_case(case)


def test_score_accuracy_counts_only_live_cases_with_an_application_score() -> None:
    report = evaluate_benchmark._score_accuracy_report(
        [
            {"actual_score": 100.0, "score_matches": True},
            {"actual_score": 50.0, "score_matches": False},
            {"actual_score": None, "score_matches": False},
        ]
    )

    assert report == {
        "correct": 1,
        "scored": 2,
        "accuracy": 0.5,
        "exact_two_decimal_match": True,
        "denominator": "executed live cases with a reported application score",
    }


def test_score_accuracy_is_undefined_when_no_live_case_has_a_score() -> None:
    report = evaluate_benchmark._score_accuracy_report(
        [{"actual_score": None, "score_matches": False}]
    )

    assert report["correct"] == 0
    assert report["scored"] == 0
    assert report["accuracy"] is None


@pytest.mark.parametrize(
    ("overrides", "expected_blocker"),
    [
        ({"bedrock_model_id": "amazon.nova-pro-v1:0"}, "must match the approved pilot model"),
        ({"aws_region": "us-east-1"}, "must match the approved pilot region"),
    ],
)
def test_unapproved_model_or_region_blocks_the_plan(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, object],
    expected_blocker: str,
) -> None:
    client = prepare_runner(monkeypatch, valid_settings(**overrides))

    report = evaluate_benchmark._bedrock_report(evaluate_benchmark._load_cases())

    assert report["status"] == "BLOCKED"
    assert any(expected_blocker in blocker for blocker in report["blockers"])
    client.assert_not_called()
    client.session_factory.assert_not_called()


@pytest.mark.parametrize(
    ("overrides", "expected_blocker"),
    [
        ({"bedrock_model_id": None}, "BEDROCK_MODEL_ID is not configured"),
        ({"aws_region": None}, "AWS_REGION is not configured"),
    ],
)
def test_missing_model_or_region_blocks_the_plan(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, object],
    expected_blocker: str,
) -> None:
    client = prepare_runner(monkeypatch, valid_settings(**overrides))

    report = evaluate_benchmark._bedrock_report(evaluate_benchmark._load_cases())

    assert report["status"] == "BLOCKED"
    assert any(expected_blocker in blocker for blocker in report["blockers"])
    client.assert_not_called()


def test_wrong_provider_blocks_without_mock_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings(llm_provider="mock")
    client = prepare_runner(monkeypatch, settings)
    provider_factory = Mock(side_effect=AssertionError("provider must not be constructed"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(evaluate_benchmark._load_cases())

    assert report["status"] == "BLOCKED"
    assert any("must be set to bedrock" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()


def test_live_flag_without_separate_confirmation_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    provider_factory = Mock(side_effect=AssertionError("live provider must not be constructed"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert any("--confirmation" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()
    client.session_factory.assert_not_called()


def test_missing_cost_risk_acceptance_blocks_before_credential_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = prepare_runner(monkeypatch, valid_settings())

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert any("not a hard billing cap" in blocker for blocker in report["blockers"])
    client.session_factory.assert_not_called()
    client.assert_not_called()


@pytest.mark.parametrize(
    ("approved_model_id", "approved_region", "expected_blocker"),
    [
        ("amazon.nova-pro-v1:0", REGION, "--approved-model-id"),
        (MODEL_ID, "us-east-1", "--approved-region"),
    ],
)
def test_approval_model_or_region_mismatch_blocks_before_credentials(
    monkeypatch: pytest.MonkeyPatch,
    approved_model_id: str,
    approved_region: str,
    expected_blocker: str,
) -> None:
    client = prepare_runner(monkeypatch, valid_settings())

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=approved_model_id,
        approved_region=approved_region,
    )

    assert report["status"] == "BLOCKED"
    assert any(expected_blocker in blocker for blocker in report["blockers"])
    client.session_factory.assert_not_called()
    client.assert_not_called()


def test_invocation_budget_is_checked_before_live_provider_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    monkeypatch.setattr(evaluate_benchmark, "PILOT_MAX_INVOCATIONS", 2)
    provider_factory = Mock(side_effect=AssertionError("budget must block execution"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert any("invocation budget" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()


def test_token_budget_is_checked_before_live_provider_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    monkeypatch.setattr(evaluate_benchmark, "PILOT_MAX_INPUT_TOKENS", 100)
    provider_factory = Mock(side_effect=AssertionError("budget must block execution"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert any("input budget" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()


def test_per_case_token_budget_is_checked_before_live_provider_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    monkeypatch.setattr(evaluate_benchmark, "PILOT_MAX_INPUT_TOKENS_PER_CASE", 1)
    provider_factory = Mock(side_effect=AssertionError("budget must block execution"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert any("per-case input budget" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()


def test_estimated_cost_over_budget_blocks_before_live_provider_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    monkeypatch.setattr(
        evaluate_benchmark,
        "PILOT_ESTIMATED_BUDGET_USD",
        Decimal("0.0000001"),
    )
    provider_factory = Mock(side_effect=AssertionError("cost budget must block execution"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert any("cost exceeds" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()


@pytest.mark.parametrize(
    ("prices", "expected_cost"),
    [
        ((Decimal("0.063"), Decimal("0.252")), Decimal("0.001278144")),
    ],
)
def test_cost_calculation_uses_per_million_token_rates(
    prices: tuple[Decimal, Decimal],
    expected_cost: Decimal,
) -> None:
    cost = evaluate_benchmark._cost_usd(
        8000,
        3072,
        prices,
    )

    assert cost == expected_cost


def test_approved_execution_accounts_for_each_invocation_and_actual_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    fake_provider = Mock()
    fake_provider.generate.return_value = GenerationResult(
        text="synthetic",
        input_tokens=10,
        output_tokens=5,
    )
    provider_factory = Mock(return_value=fake_provider)
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    def run_case(case: dict[str, object], provider: object, index: int) -> dict[str, object]:
        provider.generate("synthetic system", "synthetic input")
        return {
            "case_id": case["id"],
            "automated_status": "PASS",
            "actual_score": 100.0,
            "score_matches": index != 2,
            "requirements": [],
            "unexpected_requirements": [],
            "unexpected_requirement_details": [],
            "evidence_resolved": 0,
            "evidence_expected": 0,
            "recommendation_count": 0,
            "duplicate_recommendation_count": 0,
        }

    monkeypatch.setattr(evaluate_benchmark, "_check_live_case", run_case)
    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "REVIEW_REQUIRED"
    assert report["invocations"] == {"attempted": 3, "completed": 3, "maximum": 3}
    assert report["score_accuracy"] == {
        "correct": 2,
        "scored": 3,
        "accuracy": 2 / 3,
        "exact_two_decimal_match": True,
        "denominator": "executed live cases with a reported application score",
    }
    assert report["token_usage"]["input_tokens"] == 30
    assert report["token_usage"]["output_tokens"] == 15
    assert report["token_usage"]["actual_cost_usd"] == float(
        Decimal("30") * Decimal("0.063") / Decimal(1_000_000)
        + Decimal("15") * Decimal("0.252") / Decimal(1_000_000)
    )
    provider_factory.assert_called_once_with(
        settings,
        max_attempts=1,
        timeout_seconds=60,
        max_output_tokens=1024,
    )
    assert fake_provider.generate.call_count == 3
    client.assert_not_called()
    client.session_factory.assert_called_once()
    client.session_factory.return_value.get_credentials.assert_called_once()


def test_failed_pilot_call_is_counted_and_stops_before_next_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    fake_provider = Mock()
    fake_provider.generate.side_effect = ProviderError("synthetic failure")
    monkeypatch.setattr(
        evaluate_benchmark,
        "BedrockProvider",
        Mock(return_value=fake_provider),
    )

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "FAIL"
    assert report["invocations"] == {"attempted": 1, "completed": 0, "maximum": 3}
    assert report["unattempted_case_ids"] == list(evaluate_benchmark.PILOT_CASE_IDS[1:])
    fake_provider.generate.assert_called_once()
    client.assert_not_called()


def test_missing_credentials_block_before_provider_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    client.session_factory.return_value.get_credentials.return_value = None
    provider_factory = Mock(side_effect=AssertionError("credentials must block execution"))
    monkeypatch.setattr(evaluate_benchmark, "BedrockProvider", provider_factory)

    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["status"] == "BLOCKED"
    assert report["credential_check"] == "MISSING"
    assert any("credential provider" in blocker for blocker in report["blockers"])
    provider_factory.assert_not_called()
    client.assert_not_called()


def test_actual_input_budget_overrun_stops_the_remaining_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    fake_provider = Mock()
    fake_provider.generate.return_value = GenerationResult(
        text="synthetic",
        input_tokens=evaluate_benchmark.PILOT_MAX_INPUT_TOKENS + 1,
        output_tokens=5,
    )
    monkeypatch.setattr(
        evaluate_benchmark,
        "BedrockProvider",
        Mock(return_value=fake_provider),
    )

    def run_case(case: dict[str, object], provider: object, index: int) -> dict[str, object]:
        provider.generate("synthetic system", "synthetic input")
        return {
            "case_id": case["id"],
            "automated_status": "PASS",
            "requirements": [],
            "unexpected_requirements": [],
            "unexpected_requirement_details": [],
            "evidence_resolved": 0,
            "evidence_expected": 0,
            "recommendation_count": 0,
            "duplicate_recommendation_count": 0,
        }

    monkeypatch.setattr(evaluate_benchmark, "_check_live_case", run_case)
    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["budget_enforcement_status"] == "ACTUAL_USAGE_EXCEEDED_BUDGET"
    assert report["invocations"] == {"attempted": 1, "completed": 1, "maximum": 3}
    assert report["unattempted_case_ids"] == list(evaluate_benchmark.PILOT_CASE_IDS[1:])
    fake_provider.generate.assert_called_once()
    client.assert_not_called()


def test_missing_usage_is_reported_as_unknown_not_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    fake_provider = Mock()
    fake_provider.generate.return_value = GenerationResult(text="synthetic")
    monkeypatch.setattr(
        evaluate_benchmark,
        "BedrockProvider",
        Mock(return_value=fake_provider),
    )

    def run_case(case: dict[str, object], provider: object, index: int) -> dict[str, object]:
        provider.generate("synthetic system", "synthetic input")
        return {
            "case_id": case["id"],
            "automated_status": "PASS",
            "requirements": [],
            "unexpected_requirements": [],
            "unexpected_requirement_details": [],
            "evidence_resolved": 0,
            "evidence_expected": 0,
            "recommendation_count": 0,
            "duplicate_recommendation_count": 0,
        }

    monkeypatch.setattr(evaluate_benchmark, "_check_live_case", run_case)
    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["budget_enforcement_status"] == "UNVERIFIABLE_USAGE_MISSING"
    assert report["token_usage"]["input_tokens"] is None
    assert report["token_usage"]["output_tokens"] is None
    assert report["token_usage"]["known_input_tokens"] is None
    assert report["token_usage"]["known_output_tokens"] is None
    assert report["token_usage"]["unknown_usage_invocations"] == 1
    assert report["token_usage"]["actual_cost_usd"] is None
    assert report["token_usage"]["complete"] is False
    assert fake_provider.generate.call_count == 1
    client.assert_not_called()


def test_actual_cost_overrun_stops_the_remaining_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = valid_settings()
    client = prepare_runner(monkeypatch, settings)
    monkeypatch.setattr(
        evaluate_benchmark,
        "PILOT_ESTIMATED_BUDGET_USD",
        Decimal("1"),
    )
    live_plan = evaluate_benchmark._live_plan

    def plan_before_price_change(cases: list[dict[str, object]], plan_settings: Settings) -> dict[str, object]:
        plan = live_plan(cases, plan_settings)
        monkeypatch.setattr(
            evaluate_benchmark,
            "PILOT_PRICE_PER_MILLION_USD",
            {MODEL_ID: {REGION: (Decimal("100"), Decimal("100"))}},
        )
        return plan

    monkeypatch.setattr(evaluate_benchmark, "_live_plan", plan_before_price_change)
    fake_provider = Mock()
    fake_provider.generate.return_value = GenerationResult(
        text="synthetic",
        input_tokens=4000,
        output_tokens=1024,
    )
    monkeypatch.setattr(
        evaluate_benchmark,
        "BedrockProvider",
        Mock(return_value=fake_provider),
    )

    def run_case(case: dict[str, object], provider: object, index: int) -> dict[str, object]:
        provider.generate("synthetic system", "synthetic input")
        return {
            "case_id": case["id"],
            "automated_status": "PASS",
            "requirements": [],
            "unexpected_requirements": [],
            "unexpected_requirement_details": [],
            "evidence_resolved": 0,
            "evidence_expected": 0,
            "recommendation_count": 0,
            "duplicate_recommendation_count": 0,
        }

    monkeypatch.setattr(evaluate_benchmark, "_check_live_case", run_case)
    report = evaluate_benchmark._bedrock_report(
        evaluate_benchmark._load_cases(),
        execute_live=True,
        confirmation=evaluate_benchmark.PILOT_CONFIRMATION,
        cost_risk_acceptance=evaluate_benchmark.PILOT_COST_RISK_CONFIRMATION,
        approved_model_id=MODEL_ID,
        approved_region=REGION,
    )

    assert report["budget_enforcement_status"] == "ACTUAL_COST_EXCEEDED_BUDGET"
    assert report["invocations"] == {"attempted": 2, "completed": 2, "maximum": 3}
    assert report["unattempted_case_ids"] == [evaluate_benchmark.PILOT_CASE_IDS[2]]
    assert fake_provider.generate.call_count == 2
    client.assert_not_called()


# --- Requirement-name normalization (taxonomy) regression tests -------------
#
# These cover the observed live failure: the model returned
# "AWS cloud experience" where the fixture expected "AWS".  Exact equality made
# every strict check fail even though the classification and score matched.
# The fix must resolve that naming difference without relaxing anything else.


def taxonomy_provider(
    requirements: list[tuple[str, str, str | None]],
) -> Mock:
    """Return a provider that emits the given (skill, classification, quote) list."""
    provider = Mock()

    def generate(_system: str, user: str) -> GenerationResult:
        chunk = json.loads(user)["resume_chunks"][0]
        payload = []
        for skill, classification, quote in requirements:
            requirement: dict[str, object] = {
                "skill": skill,
                "normalized_skill": skill.casefold(),
                "importance": "required",
                "description": f"Required: {skill}.",
                "classification": classification,
                "evidence": None,
                "explanation": "Synthetic evaluation classification.",
            }
            if quote is not None:
                start = chunk["text"].index(quote)
                requirement["evidence_reference"] = {
                    "source_document_id": chunk["document_id"],
                    "chunk_id": chunk["chunk_id"],
                    "start_offset": start,
                    "end_offset": start + len(quote),
                    "evidence_type": (
                        "direct" if classification == "full" else "partial"
                    ),
                }
            payload.append(requirement)
        return GenerationResult(
            text=json.dumps(
                {
                    "requirements": payload,
                    "resume_recommendations": [],
                    "skills_to_develop": [],
                }
            ),
            stop_reason="end_turn",
        )

    provider.generate.side_effect = generate
    return provider


def aws_case() -> dict:
    return {
        "id": "aws-phrase-label",
        "scenario": "AWS services in professional work, phrase-labelled requirement",
        "resume": "Professional experience: Built services using AWS Lambda and S3.",
        "job": "Required: AWS cloud experience.",
        "expected_rationale": "AWS Lambda and S3 are provider-specific evidence.",
        "expected": {
            "requirements": [
                {"skill": "AWS", "classification": "full", "evidence": "selected-resume"}
            ],
            "score": 100,
            "recommendations": "no-aws-gap",
        },
    }


def test_taxonomy_resolves_phrase_label_to_canonical_requirement() -> None:
    provider = evaluate_benchmark._CaptureProvider(
        taxonomy_provider([("AWS cloud experience", "full", "Built services using AWS Lambda and S3.")])
    )

    result = evaluate_benchmark._check_live_case(aws_case(), provider, 1)

    assert result["automated_status"] == "PASS"
    assert result["exact_requirement_set_matches"] is False
    assert result["semantic_requirement_set_matches"] is True
    assert result["requirement_set_matches"] is False
    assert result["unexpected_requirements"] == []
    assert result["requirements"][0]["match_basis"] == "taxonomy"
    assert result["requirements"][0]["actual_skill"] == "AWS cloud experience"
    assert result["naming_differences"] == [
        {
            "expected_skill": "AWS",
            "actual_skill": "AWS cloud experience",
            "canonical_skill": "aws",
        }
    ]
    assert result["classification_correct"] == result["classification_scored"] == 1


def test_taxonomy_does_not_relax_a_wrong_classification() -> None:
    provider = evaluate_benchmark._CaptureProvider(
        taxonomy_provider([("AWS cloud experience", "partial", "Built services using AWS Lambda and S3.")])
    )

    result = evaluate_benchmark._check_live_case(aws_case(), provider, 1)

    assert result["requirements"][0]["match_basis"] == "taxonomy"
    assert result["requirements"][0]["classification_matches"] is False
    assert result["automated_status"] == "FAIL"


def test_taxonomy_does_not_conflate_distinct_technologies() -> None:
    case = {
        "id": "java-vs-javascript",
        "scenario": "Only JavaScript is evidenced",
        "resume": "Professional experience: Used JavaScript in browser applications.",
        "job": "Required: Java and JavaScript development.",
        "expected_rationale": "JavaScript must not be cross-matched to Java.",
        "expected": {
            "requirements": [
                {"skill": "Java", "classification": "missing", "evidence": None},
                {"skill": "JavaScript", "classification": "full", "evidence": "selected-resume"},
            ],
            "score": 50,
            "recommendations": "do-not-cross-match",
        },
    }
    provider = evaluate_benchmark._CaptureProvider(
        taxonomy_provider([("JavaScript", "full", "Used JavaScript in browser applications.")])
    )

    result = evaluate_benchmark._check_live_case(case, provider, 1)

    java = next(item for item in result["requirements"] if item["skill"] == "Java")
    assert java["match_basis"] == "none"
    assert java["actual_classification"] is None
    assert java["classification_matches"] is False
    assert result["automated_status"] == "FAIL"


def test_ambiguous_alias_never_matches() -> None:
    expected = [{"skill": "AWS", "classification": "full", "evidence": "selected-resume"}]
    actual = [
        SimpleNamespace(normalized_skill="AWS cloud", skill="AWS cloud"),
        SimpleNamespace(
            normalized_skill="AWS cloud experience", skill="AWS cloud experience"
        ),
    ]

    resolutions, canonical_groups = evaluate_benchmark._resolve_requirements(expected, actual)

    _, canonical_key, observed, basis = resolutions[0]
    assert canonical_key == "aws"
    assert observed is None
    assert basis == "ambiguous"
    assert len(canonical_groups["aws"]) == 2


def test_canonical_taxonomy_merges_only_reviewed_aliases() -> None:
    from scripts.skill_taxonomy import canonical_skill_key

    assert canonical_skill_key("AWS cloud experience") == "aws"
    assert canonical_skill_key("Amazon Web Services") == "aws"
    assert canonical_skill_key("aws") == "aws"
    assert canonical_skill_key("Python experience") == "python"
    assert canonical_skill_key("Postgres") == canonical_skill_key("PostgreSQL")
    assert canonical_skill_key("JavaScript") != canonical_skill_key("Java")
    assert canonical_skill_key("Cloud experience") == "cloud"


def test_evidence_lexical_support_is_conservative() -> None:
    from scripts.skill_taxonomy import evidence_mentions_skill

    assert evidence_mentions_skill("Built services using AWS Lambda and S3.", "AWS")
    assert evidence_mentions_skill("Personal project: Built a prototype using Amazon Bedrock.", "AWS")
    assert not evidence_mentions_skill("Integrated a generic generative AI API.", "AWS")
    assert not evidence_mentions_skill("Used JavaScript in browser applications.", "Java")
    assert not evidence_mentions_skill(None, "AWS")


def test_live_case_records_lexical_evidence_support_separately_from_provenance() -> None:
    provider = evaluate_benchmark._CaptureProvider(
        taxonomy_provider([("AWS cloud experience", "full", "Built services using AWS Lambda and S3.")])
    )

    result = evaluate_benchmark._check_live_case(aws_case(), provider, 1)

    assert result["evidence_resolved"] == result["evidence_expected"] == 1
    assert result["evidence_lexically_supported"] == 1
    assert result["evidence_source_documents_matching_resume"] == 1
    assert (
        result["requirements"][0]["evidence_lexically_supports_requirement"] is True
    )


def test_aws_professional_fixture_remains_a_full_evidence_expectation() -> None:
    """Guard the historical fixture against being weakened to force a pass."""
    case = next(
        item
        for item in evaluate_benchmark._load_cases()
        if item["id"] == "aws-services-professional"
    )
    requirement = case["expected"]["requirements"][0]

    assert requirement["skill"] == "AWS"
    assert requirement["classification"] == "full"
    assert requirement["evidence"] == "selected-resume"
    assert case["expected"]["score"] == 100
