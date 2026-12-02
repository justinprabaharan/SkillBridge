import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import boto3
import pytest

from app.config import Settings
from app.providers import GenerationResult, LLMProvider, MockProvider, ProviderError
from scripts import run_synthetic_five_case as runner


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "synthetic_five_case_grounding.json"
CASES: list[dict[str, Any]] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
CASE_BY_ID = {case["id"]: case for case in CASES}


class FixtureResponseProvider(LLMProvider):
    def __init__(self, input_tokens: int = 100, output_tokens: int = 80) -> None:
        self.calls = 0
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

    def generate(self, _system_prompt: str, user_prompt: str) -> GenerationResult:
        self.calls += 1
        prompt = json.loads(user_prompt)
        case = CASES[self.calls - 1]
        chunks = prompt["resume_chunks"]
        requirements = []
        for expected in case["requirements"]:
            evidence = expected["evidence"]
            reference = None
            if evidence is not None:
                chunk = next(item for item in chunks if evidence in item["text"])
                start = chunk["text"].index(evidence)
                reference = {
                    "source_document_id": chunk["document_id"],
                    "chunk_id": chunk["chunk_id"],
                    "start_offset": start,
                    "end_offset": start + len(evidence),
                    "evidence_type": (
                        "partial"
                        if expected["classification"] == "partial"
                        else "direct"
                    ),
                }
            requirements.append({
                "skill": expected["skill"],
                "normalized_skill": expected["skill"].casefold(),
                "importance": "required",
                "description": expected["description"],
                "classification": expected["classification"],
                "evidence": None,
                "explanation": expected["explanation"],
                "evidence_reference": reference,
            })
        return GenerationResult(
            text=json.dumps({
                "requirements": requirements,
                "resume_recommendations": [],
                "skills_to_develop": [],
            }),
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            stop_reason="end_turn",
            latency_ms=5,
            http_status_code=200,
        )


class FailingProvider(LLMProvider):
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, _system_prompt: str, _user_prompt: str) -> GenerationResult:
        self.calls += 1
        raise ProviderError("Bedrock service request failed.")


def _plan() -> dict[str, Any]:
    return runner.build_execution_plan(CASES)


def test_runner_has_exact_five_case_allowlist_and_plan() -> None:
    plan = _plan()

    assert runner.APPROVED_CASE_IDS == (
        "case-1-professional-python-fastapi",
        "case-2-aws-personal-project",
        "case-3-skills-only-python-fastapi",
        "case-4-python-only-professional",
        "case-5-neither-demonstrated",
    )
    assert plan["planned_case_ids"] == list(runner.APPROVED_CASE_IDS)
    assert plan["analysis_request_count"] == 5
    assert plan["chat_request_count"] == 0
    assert plan["retries"] == 0
    assert plan["output_budget"] == {
        "per_request_tokens": 1024,
        "aggregate_tokens": 5120,
    }


def test_runner_uses_exact_in_memory_settings_without_environment_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("AWS_REGION", "wrong-region")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "wrong-model")

    settings = runner._fixed_settings()

    assert settings.llm_provider == "bedrock"
    assert settings.aws_region == runner.REGION
    assert settings.bedrock_model_id == runner.MODEL_ID
    assert settings.bedrock_max_attempts == 1
    assert settings.bedrock_max_output_tokens == 1024
    assert os.environ["LLM_PROVIDER"] == "mock"


def test_preflight_accepts_only_the_named_browser_login_credential_source() -> None:
    credentials = SimpleNamespace(method="login")

    assert runner._is_approved_browser_profile(
        credentials,
        {"login_session": "present-but-not-reported"},
    )
    assert not runner._is_approved_browser_profile(
        SimpleNamespace(method="sso"),
        {"sso_session": "present"},
    )
    assert not runner._is_approved_browser_profile(
        SimpleNamespace(method="login"),
        {},
    )


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({
            "modelId": "amazon.nova-lite-v1",
            "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE",
            "agreementAvailability": {"status": "AVAILABLE"},
        }, "are available"),
        ({"authorizationStatus": "AUTHORIZED"}, "missing model identifier"),
        ({
            "modelId": "amazon.nova-pro-v1",
            "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE",
            "agreementAvailability": {"status": "AVAILABLE"},
        }, "different model"),
        ({
            "modelId": "amazon.nova-lite-v1",
            "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE",
            "agreementAvailability": {"status": "AVAILABLE"},
        }, "missing authorization"),
        ({
            "modelId": "amazon.nova-lite-v1",
            "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "NOT_AVAILABLE",
            "regionAvailability": "AVAILABLE",
            "agreementAvailability": {"status": "AVAILABLE"},
        }, "entitlement is unavailable"),
        ({
            "modelId": "amazon.nova-lite-v1",
            "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "NOT_AVAILABLE",
            "agreementAvailability": {"status": "AVAILABLE"},
        }, "region"),
        ({
            "modelId": "amazon.nova-lite-v1",
            "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE",
        }, "missing agreement"),
        ({
            "modelId": "amazon.nova-lite-v1",
            "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE",
            "agreementAvailability": {"status": "NOT_AVAILABLE"},
        }, "agreement is unavailable"),
        (None, "malformed"),
    ],
)
def test_model_availability_response_validation(
    response: object,
    expected: str,
) -> None:
    valid, detail = runner.validate_model_availability(
        response,
        runner.MODEL_ID,
    )
    assert (valid, expected in detail) == (
        expected == "are available",
        True,
    )


@pytest.mark.parametrize(
    "case_ids",
    [
        (*runner.APPROVED_CASE_IDS[:-1], "unknown-case"),
        (*runner.APPROVED_CASE_IDS[:-1], runner.APPROVED_CASE_IDS[0]),
    ],
)
def test_runner_rejects_unknown_or_duplicate_case_ids(
    case_ids: tuple[str, ...],
) -> None:
    with pytest.raises(ValueError, match="exactly the five approved"):
        runner._validate_case_ids(case_ids)


def test_runner_rejects_fixture_mutations_and_duplicates() -> None:
    duplicate = [*CASES[:-1], {**CASES[0]}]

    with pytest.raises(ValueError, match="exactly the approved cases"):
        runner.build_execution_plan(duplicate)


def test_fixture_loader_rejects_unapproved_fixture_bytes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    modified_fixture = tmp_path / "synthetic_five_case_grounding.json"
    modified_fixture.write_text(json.dumps(CASES), encoding="utf-8")
    monkeypatch.setattr(runner, "FIXTURE_PATH", modified_fixture)

    with pytest.raises(ValueError, match="integrity check failed"):
        runner.load_approved_fixture()


def test_exactly_five_analysis_calls_and_no_chat_requests() -> None:
    provider = FixtureResponseProvider()

    report = runner.execute_cases(CASES, provider, _plan())

    assert report["status"] == "PASS_AUTOMATED"
    assert report["analysis_requests_attempted"] == 5
    assert report["chat_requests_attempted"] == 0
    assert report["retries"] == 0
    assert provider.calls == 5
    assert len(report["cases"]) == 5


def test_first_failure_stops_without_retry_or_fallback() -> None:
    provider = FailingProvider()

    report = runner.execute_cases(CASES, provider, _plan())

    assert report["status"] == "FAIL_STOPPED"
    assert report["analysis_requests_attempted"] == 1
    assert report["failed_case_id"] == runner.APPROVED_CASE_IDS[0]
    assert report["retries"] == 0
    assert provider.calls == 1
    assert len(report["cases"]) == 0


def test_provider_guard_rejects_a_second_analysis_for_one_case() -> None:
    delegate = Mock(spec=LLMProvider)
    delegate.generate.return_value = GenerationResult(
        text="synthetic", http_status_code=200
    )
    tracked = runner._SingleAnalysisProvider(delegate)
    tracked.begin_case()

    tracked.generate("system", "first synthetic request")
    with pytest.raises(RuntimeError, match="one analysis request"):
        tracked.generate("system", "second synthetic request")

    assert tracked.calls == 1
    delegate.generate.assert_called_once()


def test_actual_per_case_and_aggregate_input_budgets_stop_the_run() -> None:
    per_case_provider = FixtureResponseProvider(
        input_tokens=runner.MAX_INPUT_TOKENS_PER_CASE + 1
    )
    per_case_report = runner.execute_cases(CASES, per_case_provider, _plan())
    assert per_case_report["status"] == "FAIL_STOPPED"
    assert per_case_report["analysis_requests_attempted"] == 1
    assert per_case_provider.calls == 1

    aggregate_provider = FixtureResponseProvider(
        input_tokens=runner.MAX_INPUT_TOKENS_PER_CASE
    )
    aggregate_report = runner.execute_cases(CASES, aggregate_provider, _plan())
    assert aggregate_report["status"] == "FAIL_STOPPED"
    assert aggregate_report["analysis_requests_attempted"] == 2
    assert aggregate_provider.calls == 2
    assert aggregate_report["aggregate_input_tokens"] == (
        runner.MAX_INPUT_TOKENS_PER_CASE * 2
    )


def test_invalid_response_stops_before_the_next_case() -> None:
    provider = Mock(spec=LLMProvider)
    provider.generate.return_value = GenerationResult(
        text="not JSON",
        input_tokens=10,
        output_tokens=10,
        stop_reason="end_turn",
        http_status_code=200,
    )

    report = runner.execute_cases(CASES, provider, _plan())

    assert report["status"] == "FAIL_STOPPED"
    assert report["analysis_requests_attempted"] == 1
    assert report["failed_case_id"] == runner.APPROVED_CASE_IDS[0]
    provider.generate.assert_called_once()


def test_per_case_and_aggregate_input_budgets_are_enforced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        runner,
        "_estimate_input_tokens",
        lambda _case: (100, runner.MAX_INPUT_TOKENS_PER_CASE + 1),
    )

    per_case_plan = runner.build_execution_plan(CASES)

    assert per_case_plan["status"] == "BLOCKED"
    assert any("per-case" in blocker for blocker in per_case_plan["blockers"])

    monkeypatch.setattr(
        runner,
        "_estimate_input_tokens",
        lambda _case: (100, runner.MAX_INPUT_TOKENS_TOTAL // 5 + 1),
    )
    aggregate_plan = runner.build_execution_plan(CASES)

    assert aggregate_plan["status"] == "BLOCKED"
    assert any("aggregate input" in blocker for blocker in aggregate_plan["blockers"])


def test_aggregate_output_budget_is_explicitly_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runner, "MAX_OUTPUT_TOKENS_TOTAL", 5119)

    plan = runner.build_execution_plan(CASES)

    assert plan["status"] == "BLOCKED"
    assert any("aggregate output" in blocker for blocker in plan["blockers"])


def test_execution_rejects_modified_request_or_budget_plan() -> None:
    modified = _plan()
    modified["analysis_request_count"] = 6
    provider = FixtureResponseProvider()

    report = runner.execute_cases(CASES, provider, modified)

    assert report["status"] == "BLOCKED"
    assert provider.calls == 0


def test_preflight_failure_prevents_provider_creation() -> None:
    aws_preflight = Mock(return_value={"blockers": ["synthetic preflight blocker"]})
    provider_factory = Mock()

    result = runner.run_validation(
        CASES,
        Settings(_env_file=None),
        aws_preflight=aws_preflight,
        provider_factory=provider_factory,
    )

    assert result["status"] == "BLOCKED"
    assert result["cases"] == []
    provider_factory.assert_not_called()


def test_local_configuration_failure_makes_no_aws_calls() -> None:
    session_factory = Mock()

    result = runner.run_aws_preflight(
        Settings(_env_file=None),
        session_factory=session_factory,
    )

    assert result["blockers"]
    session_factory.assert_not_called()


def test_incomplete_aws_preflight_cannot_start_execution() -> None:
    aws_preflight = Mock(return_value={"blockers": [], "checks": {}})
    provider_factory = Mock()

    result = runner.run_validation(
        CASES,
        Settings(_env_file=None),
        aws_preflight=aws_preflight,
        provider_factory=provider_factory,
    )

    assert result["status"] == "BLOCKED"
    provider_factory.assert_not_called()


def test_mock_provider_is_rejected_even_after_a_passed_preflight() -> None:
    aws_preflight = Mock(return_value={
        "blockers": [],
        "checks": dict.fromkeys(runner.REQUIRED_AWS_CHECKS, True),
        "profile_source": "aws-sso",
    })
    provider_factory = Mock(return_value=MockProvider())

    result = runner.run_validation(
        CASES,
        Settings(_env_file=None),
        aws_preflight=aws_preflight,
        provider_factory=provider_factory,
    )

    assert result["status"] == "BLOCKED"
    assert result["cases"] == []


def test_live_provider_is_pinned_to_one_attempt_and_1024_output_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_client = Mock()
    client = Mock()
    client.converse.return_value = {
        "output": {"message": {"content": [{"text": "{}"}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1, "outputTokens": 1},
        "ResponseMetadata": {"HTTPStatusCode": 200},
    }
    create_client.return_value = client
    monkeypatch.setattr(boto3, "setup_default_session", Mock())
    monkeypatch.setattr("app.providers.boto3.client", create_client)
    settings = Settings(
        _env_file=None,
        llm_provider="bedrock",
        aws_region=runner.REGION,
        bedrock_model_id=runner.MODEL_ID,
        bedrock_max_attempts=1,
    )

    provider = runner._build_live_provider(settings)
    result = provider.generate("system", "synthetic")

    assert isinstance(provider, runner.BedrockProvider)
    assert (provider.model_id, provider.region) == (runner.MODEL_ID, runner.REGION)
    assert provider.max_attempts == 1
    assert provider.max_output_tokens == 1024
    assert result.http_status_code == 200
    assert create_client.call_args.kwargs["config"].retries == {
        "mode": "standard",
        "total_max_attempts": 1,
    }
    assert client.converse.call_args.kwargs["inferenceConfig"]["maxTokens"] == 1024
    client.converse.assert_called_once()


def test_report_and_logs_do_not_include_document_or_evidence_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = FixtureResponseProvider()
    document_content = CASES[0]["resume"]
    evidence_excerpt = CASES[0]["requirements"][0]["evidence"]

    with caplog.at_level(logging.INFO):
        report = runner.execute_cases(CASES, provider, _plan())

    serialized = json.dumps(report)
    assert document_content not in serialized
    assert evidence_excerpt not in serialized
    assert document_content not in caplog.text
    assert evidence_excerpt not in caplog.text
    assert "output_path" not in report


def test_execution_writes_no_persistent_response_or_evidence_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)

    runner.execute_cases(CASES, FixtureResponseProvider(), _plan())

    assert list(tmp_path.iterdir()) == []
