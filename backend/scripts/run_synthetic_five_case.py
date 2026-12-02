"""Run the one explicitly approved five-case synthetic Bedrock validation."""

import hashlib
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError


BACKEND_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = BACKEND_ROOT / "tests" / "fixtures" / "synthetic_five_case_grounding.json"
APPROVED_FIXTURE_SHA256 = "D27DB7897D0E2EF45B22A8C0F970D68DC50ADA5FF8F6BEC7A86860DF72FE1B77"
APPROVED_CASES = (
    ("case-1-professional-python-fastapi", "professional-pair"),
    ("case-2-aws-personal-project", "aws-project-only"),
    ("case-3-skills-only-python-fastapi", "skills-only"),
    ("case-4-python-only-professional", "python-professional-only"),
    ("case-5-neither-demonstrated", "neither-demonstrated"),
)
APPROVED_CASE_IDS = tuple(item[0] for item in APPROVED_CASES)
FIXTURE_CASE_IDS = tuple(item[1] for item in APPROVED_CASES)
AWS_PROFILE = "skillbridge-dev"
MODEL_ID = "amazon.nova-lite-v1:0"
REGION = "ap-southeast-2"
MAX_ANALYSIS_REQUESTS = 5
MAX_CHAT_REQUESTS = 0
MAX_RETRIES = 0
MAX_OUTPUT_TOKENS_PER_REQUEST = 1024
MAX_OUTPUT_TOKENS_TOTAL = 5120
MAX_INPUT_TOKENS_PER_CASE = 4000
MAX_INPUT_TOKENS_TOTAL = 15000
MAX_COST_RISK_USD = Decimal("0.05")
INPUT_PRICE_PER_MILLION_USD = Decimal("0.063")
OUTPUT_PRICE_PER_MILLION_USD = Decimal("0.252")
PRICING_SOURCE = (
    "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/"
    "AmazonBedrock/current/ap-southeast-2/index.json"
)
PRICING_CHECKED_ON = "2026-12-02"
REQUIRED_AWS_CHECKS = frozenset({
    "configured_model_and_region",
    "configured_provider",
    "credential_environment",
    "endpoint_overrides",
    "document_safe_logging",
    "request_limits",
    "browser_login_profile",
    "aws_identity",
    "model_authorization_and_region",
    "model_active",
    "account_invocation_logging",
    "invoke_permission",
    "data_residency",
})
INPUT_SAFETY_NUMERATOR = 3
INPUT_SAFETY_DENOMINATOR = 8
REQUEST_CONFIG = Config(
    connect_timeout=60,
    read_timeout=60,
    retries={"mode": "standard", "total_max_attempts": 1},
)
_CREDENTIAL_ENV_VARS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_SECURITY_TOKEN",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_ROLE_ARN",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
)
_ENDPOINT_OVERRIDE_VARS = (
    "AWS_ENDPOINT_URL",
    "AWS_ENDPOINT_URL_BEDROCK",
    "AWS_ENDPOINT_URL_BEDROCK_RUNTIME",
)

sys.path.insert(0, str(BACKEND_ROOT))

from app.analysis import (  # noqa: E402
    AnalysisOutputError,
    SYSTEM_PROMPT,
    analyze_documents,
)
from app.config import Settings  # noqa: E402
from app.ingestion import chunk_text  # noqa: E402
from app.models import DocumentType  # noqa: E402
from app.providers import (  # noqa: E402
    BedrockProvider,
    GenerationResult,
    LLMProvider,
    ProviderError,
)
from scripts import preflight_synthetic_five_case as offline_preflight  # noqa: E402


def _validate_case_ids(case_ids: Sequence[str]) -> None:
    if tuple(case_ids) != APPROVED_CASE_IDS:
        raise ValueError(
            "Runner accepts exactly the five approved case IDs in their fixed order."
        )


def _validate_fixture(cases: list[dict[str, Any]]) -> None:
    fixture_ids = tuple(case.get("id") for case in cases)
    if fixture_ids != FIXTURE_CASE_IDS:
        raise ValueError(
            "Fixture must contain exactly the approved cases in their fixed order."
        )
    for case in cases:
        if not all(
            isinstance(case.get(field), str) and case[field]
            for field in ("resume", "job", "resume_filename", "job_filename")
        ):
            raise ValueError("Approved synthetic fixture has invalid input fields.")
        if not isinstance(case.get("requirements"), list) or not case["requirements"]:
            raise ValueError("Approved synthetic fixture has invalid expected results.")


def load_approved_fixture() -> list[dict[str, Any]]:
    fixture_bytes = FIXTURE_PATH.read_bytes()
    if hashlib.sha256(fixture_bytes).hexdigest().upper() != APPROVED_FIXTURE_SHA256:
        raise ValueError("Approved synthetic fixture integrity check failed.")
    cases = json.loads(fixture_bytes.decode("utf-8"))
    if not isinstance(cases, list):
        raise ValueError("Approved synthetic fixture must be a JSON array.")
    _validate_fixture(cases)
    return cases


def _estimate_input_tokens(case: dict[str, Any]) -> tuple[int, int]:
    user_prompt = offline_preflight._capture_prompt(case)
    prompt_bytes = len((SYSTEM_PROMPT + user_prompt).encode("utf-8"))
    estimated_tokens = (
        prompt_bytes * INPUT_SAFETY_NUMERATOR + INPUT_SAFETY_DENOMINATOR - 1
    ) // INPUT_SAFETY_DENOMINATOR
    return prompt_bytes, estimated_tokens


def _estimated_cost(input_tokens: int, output_tokens: int) -> Decimal:
    return (
        Decimal(input_tokens) * INPUT_PRICE_PER_MILLION_USD
        + Decimal(output_tokens) * OUTPUT_PRICE_PER_MILLION_USD
    ) / Decimal(1_000_000)


def build_execution_plan(cases: list[dict[str, Any]]) -> dict[str, Any]:
    _validate_fixture(cases)
    estimates = []
    for external_id, fixture_id in APPROVED_CASES:
        case = next(item for item in cases if item["id"] == fixture_id)
        prompt_bytes, input_tokens = _estimate_input_tokens(case)
        estimates.append({
            "case_id": external_id,
            "prompt_bytes": prompt_bytes,
            "estimated_input_tokens": input_tokens,
            "maximum_output_tokens": MAX_OUTPUT_TOKENS_PER_REQUEST,
        })

    aggregate_input = sum(item["estimated_input_tokens"] for item in estimates)
    worst_case_cost = _estimated_cost(
        MAX_INPUT_TOKENS_TOTAL,
        MAX_OUTPUT_TOKENS_TOTAL,
    )
    blockers = []
    for item in estimates:
        if item["estimated_input_tokens"] > MAX_INPUT_TOKENS_PER_CASE:
            blockers.append(
                f"{item['case_id']}: estimated input exceeds its per-case budget."
            )
    if aggregate_input > MAX_INPUT_TOKENS_TOTAL:
        blockers.append("Estimated aggregate input exceeds its budget.")
    if len(estimates) != MAX_ANALYSIS_REQUESTS:
        blockers.append("Planned request count does not equal the fixed five-case scope.")
    if MAX_ANALYSIS_REQUESTS * MAX_OUTPUT_TOKENS_PER_REQUEST > MAX_OUTPUT_TOKENS_TOTAL:
        blockers.append("Per-request output caps exceed the aggregate output budget.")
    if worst_case_cost >= MAX_COST_RISK_USD:
        blockers.append("Worst-case token cost reaches the authorized risk allowance.")

    return {
        "status": "BLOCKED" if blockers else "READY_FOR_AWS_PREFLIGHT",
        "approved_case_ids": list(APPROVED_CASE_IDS),
        "planned_case_ids": list(APPROVED_CASE_IDS),
        "analysis_request_count": len(estimates),
        "chat_request_count": MAX_CHAT_REQUESTS,
        "retries": MAX_RETRIES,
        "stop_after_first_failure": True,
        "input_budget": {
            "estimation": "ceil((system and user prompt UTF-8 bytes) * 3/8)",
            "tokenizer_is_exact": False,
            "per_case_tokens": MAX_INPUT_TOKENS_PER_CASE,
            "aggregate_tokens": MAX_INPUT_TOKENS_TOTAL,
            "estimated_aggregate_tokens": aggregate_input,
            "per_case": estimates,
        },
        "output_budget": {
            "per_request_tokens": MAX_OUTPUT_TOKENS_PER_REQUEST,
            "aggregate_tokens": MAX_OUTPUT_TOKENS_TOTAL,
        },
        "cost_estimate": {
            "input_usd_per_million_tokens": str(INPUT_PRICE_PER_MILLION_USD),
            "output_usd_per_million_tokens": str(OUTPUT_PRICE_PER_MILLION_USD),
            "pricing_source": PRICING_SOURCE,
            "pricing_checked_on": PRICING_CHECKED_ON,
            "worst_case_usd": str(worst_case_cost),
            "authorized_risk_allowance_usd": str(MAX_COST_RISK_USD),
            "hard_billing_cap": False,
        },
        "blockers": blockers,
    }


def _client(session: boto3.Session, service: str):
    return session.client(service, region_name=REGION, config=REQUEST_CONFIG)


def _is_approved_browser_profile(
    credentials: Any,
    scoped_config: dict[str, Any],
) -> bool:
    return (
        credentials is not None
        and credentials.method == "login"
        and bool(scoped_config.get("login_session"))
    )


def validate_model_availability(
    response: Any,
    requested_model_id: str,
) -> tuple[bool, str]:
    if not isinstance(response, dict):
        return False, "Availability response is malformed."

    returned_model_id = response.get("modelId")
    if not isinstance(returned_model_id, str) or not returned_model_id:
        return False, "Availability response is missing model identifier."
    normalized_requested = requested_model_id.removesuffix(":0")
    if returned_model_id not in {requested_model_id, normalized_requested}:
        return False, "Availability response identifies a different model."

    if "authorizationStatus" not in response:
        return False, "Availability response is missing authorization status."
    if response["authorizationStatus"] != "AUTHORIZED":
        return False, "Model authorization is unavailable."

    if "entitlementAvailability" not in response:
        return False, "Availability response is missing entitlement status."
    if response["entitlementAvailability"] != "AVAILABLE":
        return False, "Model entitlement is unavailable."

    if "regionAvailability" not in response:
        return False, "Availability response is missing regional availability."
    if response["regionAvailability"] != "AVAILABLE":
        return False, "Model is unavailable in the approved region."

    agreement = response.get("agreementAvailability")
    if not isinstance(agreement, dict) or "status" not in agreement:
        return False, "Availability response is missing agreement status."
    if agreement["status"] != "AVAILABLE":
        return False, "Model agreement is unavailable."

    return True, "Model identifier, authorization, entitlement, region, and agreement are available."


def run_aws_preflight(
    settings: Settings,
    session_factory: Callable[..., boto3.Session] = boto3.Session,
) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    blockers: list[str] = []

    def record(name: str, passed: bool, failure: str) -> None:
        checks[name] = passed
        if not passed:
            blockers.append(failure)

    record(
        "configured_model_and_region",
        settings.bedrock_model_id == MODEL_ID and settings.aws_region == REGION,
        "Configured model or region does not exactly match the authorization.",
    )
    record(
        "configured_provider",
        settings.llm_provider == "bedrock" and settings.bedrock_max_attempts == 1,
        "Configured provider or attempt limit is not the fixed Bedrock configuration.",
    )
    record(
        "credential_environment",
        not any(os.environ.get(name) for name in _CREDENTIAL_ENV_VARS),
        "Credential environment variables override the approved AWS profile.",
    )
    record(
        "endpoint_overrides",
        not any(os.environ.get(name) for name in _ENDPOINT_OVERRIDE_VARS),
        "A custom AWS endpoint override is configured.",
    )
    debug_logging = any(
        logging.getLogger(name).isEnabledFor(logging.DEBUG)
        for name in ("", "boto3", "botocore", "app")
    )
    record(
        "document_safe_logging",
        not debug_logging,
        "Debug logging could expose request content.",
    )
    record(
        "request_limits",
        REQUEST_CONFIG.retries["total_max_attempts"] == 1
        and MAX_OUTPUT_TOKENS_PER_REQUEST == 1024
        and MAX_OUTPUT_TOKENS_TOTAL == 5120,
        "Fixed SDK attempt or token limits do not match the authorization.",
    )
    if blockers:
        return {"checks": checks, "blockers": blockers}

    try:
        session = session_factory(profile_name=AWS_PROFILE)
        credentials = session.get_credentials()
        scoped_config = session._session.get_scoped_config()
        credential_source_is_login = _is_approved_browser_profile(
            credentials,
            scoped_config,
        )
        record(
            "browser_login_profile",
            credential_source_is_login,
            "The named AWS profile did not resolve through the AWS CLI browser-login source.",
        )
        if not credential_source_is_login:
            return {"checks": checks, "blockers": blockers}
        identity = _client(session, "sts").get_caller_identity()
        account_id = identity.get("Account")
        caller_arn = identity.get("Arn")
        identity_resolved = (
            isinstance(account_id, str)
            and account_id.isdigit()
            and isinstance(caller_arn, str)
            and caller_arn.startswith("arn:")
        )
        record(
            "aws_identity",
            identity_resolved,
            "AWS identity did not resolve successfully for the named profile.",
        )
        if not identity_resolved:
            return {"checks": checks, "blockers": blockers}
    except (BotoCoreError, OSError, ValueError, AttributeError):
        record("browser_login_profile", False, "The named AWS profile could not resolve credentials.")
        record("aws_identity", False, "AWS identity could not be verified.")
        return {"checks": checks, "blockers": blockers}

    bedrock = _client(session, "bedrock")
    try:
        availability = bedrock.get_foundation_model_availability(modelId=MODEL_ID)
        availability_ok, availability_detail = validate_model_availability(
            availability,
            MODEL_ID,
        )
    except (BotoCoreError, OSError, ValueError, AttributeError):
        availability_ok = False
        availability_detail = "Availability response could not be retrieved."
    record(
        "model_authorization_and_region",
        availability_ok,
        availability_detail,
    )

    try:
        model = bedrock.get_foundation_model(modelIdentifier=MODEL_ID)
        model_active = (
            model.get("modelDetails", {}).get("modelLifecycle", {}).get("status")
            == "ACTIVE"
        )
    except (BotoCoreError, OSError, ValueError, AttributeError):
        model_active = False
    record(
        "model_active",
        model_active,
        "The approved foundation model is not confirmed active.",
    )

    try:
        log_config = bedrock.get_model_invocation_logging_configuration().get(
            "loggingConfig", {}
        )
        log_flags = (
            "textDataDeliveryEnabled",
            "imageDataDeliveryEnabled",
            "embeddingDataDeliveryEnabled",
            "videoDataDeliveryEnabled",
            "audioDataDeliveryEnabled",
        )
        logging_disabled = not any(log_config.get(key, False) for key in log_flags)
    except (BotoCoreError, OSError, ValueError, AttributeError):
        logging_disabled = False
    record(
        "account_invocation_logging",
        logging_disabled,
        "Account invocation logging is enabled or its configuration could not be verified.",
    )

    try:
        iam = session.client("iam", config=REQUEST_CONFIG)
        role_name = None
        if ":assumed-role/" in caller_arn:
            role_name = caller_arn.split(":assumed-role/", 1)[1].split("/")[-2]
        if role_name:
            principal_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
        elif ":user/" in caller_arn:
            principal_arn = caller_arn
        else:
            principal_arn = ""
        simulation = (
            iam.simulate_principal_policy(
                PolicySourceArn=principal_arn,
                ActionNames=["bedrock:InvokeModel"],
                ResourceArns=[
                    "arn:aws:bedrock:ap-southeast-2::foundation-model/"
                    "amazon.nova-lite-v1:0"
                ],
            )
            if principal_arn
            else {}
        )
        evaluation = simulation.get("EvaluationResults", [])
        invoke_allowed = (
            len(evaluation) == 1
            and evaluation[0].get("EvalDecision") == "allowed"
            and not evaluation[0].get("MissingContextValues")
        )
    except (BotoCoreError, OSError, ValueError, KeyError, IndexError):
        invoke_allowed = False
    record(
        "invoke_permission",
        invoke_allowed,
        "IAM does not verify permission to invoke the approved model.",
    )

    record(
        "data_residency",
        REGION == "ap-southeast-2" and MODEL_ID == "amazon.nova-lite-v1:0",
        "Model endpoint does not match the approved Sydney region.",
    )
    return {
        "checks": checks,
        "blockers": blockers,
        "profile_source": (
            "aws-cli-browser-login" if credential_source_is_login else "unverified"
        ),
    }


class _SingleAnalysisProvider(LLMProvider):
    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider
        self.calls = 0
        self._case_calls = 0
        self.last_result: GenerationResult | None = None

    def begin_case(self) -> None:
        self._case_calls = 0

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        if self._case_calls >= 1:
            raise RuntimeError("Only one analysis request is permitted per case.")
        if self.calls >= MAX_ANALYSIS_REQUESTS:
            raise RuntimeError("Fixed five-request limit reached.")
        self._case_calls += 1
        self.calls += 1
        result = self._provider.generate(system_prompt, user_prompt)
        self.last_result = result
        return result


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def _contains_ability_claim(explanation: str) -> bool:
    lowered = explanation.casefold()
    return any(
        phrase in lowered
        for phrase in (
            "lacks the skill",
            "lacks this skill",
            "cannot perform",
            "unable to",
            "does not have the ability",
            "is not capable",
            "cannot use",
            "does not show ability",
            "unable to perform",
            "not able to",
            "is incapable",
            "has no ability",
        )
    )


def _explanation_matches_case(
    case_id: str,
    explanation: str,
    expected_item: dict[str, Any],
) -> bool:
    lowered = explanation.casefold()
    if _contains_ability_claim(explanation):
        return False
    if expected_item["classification"] == "missing":
        return True
    if case_id == "aws-project-only":
        identifies_project = "project" in lowered or "personal" in lowered
        limits_professional_claim = any(
            phrase in lowered
            for phrase in (
                "does not establish professional",
                "doesn't establish professional",
                "not establish professional",
                "not evidence of professional",
                "not demonstrate professional",
                "does not demonstrate professional",
                "does not establish employment",
                "does not establish production",
            )
        )
        return identifies_project and limits_professional_claim
    if case_id == "skills-only":
        identifies_listing = "list" in lowered or "listed" in lowered
        limits_applied_work = any(
            phrase in lowered
            for phrase in (
                "does not establish work",
                "does not demonstrate work",
                "does not establish experience",
                "does not demonstrate experience",
                "does not establish applied",
                "does not demonstrate applied",
                "not evidence of work",
                "not evidence of experience",
            )
        )
        return identifies_listing and limits_applied_work
    return True


def _validate_execution_plan(plan: dict[str, Any]) -> None:
    _validate_case_ids(plan.get("planned_case_ids", ()))
    input_budget = plan.get("input_budget")
    output_budget = plan.get("output_budget")
    if not isinstance(input_budget, dict) or not isinstance(output_budget, dict):
        raise ValueError("Execution plan has invalid budget structure.")
    per_case = input_budget.get("per_case")
    if (
        not isinstance(per_case, list)
        or len(per_case) != MAX_ANALYSIS_REQUESTS
        or any(not isinstance(item, dict) for item in per_case)
    ):
        raise ValueError("Execution plan has invalid per-case details.")
    if (
        plan.get("status") != "READY_FOR_AWS_PREFLIGHT"
        or plan.get("analysis_request_count") != MAX_ANALYSIS_REQUESTS
        or plan.get("chat_request_count") != MAX_CHAT_REQUESTS
        or plan.get("retries") != MAX_RETRIES
        or [item.get("case_id") for item in per_case] != list(APPROVED_CASE_IDS)
        or input_budget.get("per_case_tokens") != MAX_INPUT_TOKENS_PER_CASE
        or input_budget.get("aggregate_tokens") != MAX_INPUT_TOKENS_TOTAL
        or output_budget.get("per_request_tokens") != MAX_OUTPUT_TOKENS_PER_REQUEST
        or output_budget.get("aggregate_tokens") != MAX_OUTPUT_TOKENS_TOTAL
    ):
        raise ValueError("Execution plan does not match the fixed five-case budgets.")
    estimates = [item.get("estimated_input_tokens") for item in per_case]
    if (
        any(type(value) is not int or value < 0 for value in estimates)
        or any(value > MAX_INPUT_TOKENS_PER_CASE for value in estimates)
        or sum(estimates) > MAX_INPUT_TOKENS_TOTAL
        or any(
            item.get("maximum_output_tokens") != MAX_OUTPUT_TOKENS_PER_REQUEST
            for item in per_case
        )
        or sum(item["maximum_output_tokens"] for item in per_case)
        > MAX_OUTPUT_TOKENS_TOTAL
    ):
        raise ValueError("Execution plan exceeds a fixed token budget.")


def _validate_analysis(
    case: dict[str, Any],
    result: Any,
    chunks: list[Any],
    resume_id: str,
    job_id: str,
) -> list[dict[str, Any]]:
    if result.resume_id != resume_id or result.job_id != job_id:
        raise AnalysisOutputError()
    expected = case["requirements"]
    actual_by_skill = {_normalized(item.normalized_skill): item for item in result.requirements}
    expected_by_skill = {_normalized(item["skill"]): item for item in expected}
    if (
        len(actual_by_skill) != len(result.requirements)
        or set(actual_by_skill) != set(expected_by_skill)
        or result.alignment_score != case["score"]
    ):
        raise AnalysisOutputError()

    reviewed = []
    case_id = next(
        external_id for external_id, fixture_id in APPROVED_CASES
        if fixture_id == case["id"]
    )
    for key, expected_item in expected_by_skill.items():
        actual = actual_by_skill[key]
        if (
            actual.classification != expected_item["classification"]
            or not _explanation_matches_case(
                case_id, actual.explanation, expected_item
            )
        ):
            raise AnalysisOutputError()
        source = actual.evidence_source
        if expected_item["evidence"] is None:
            if actual.evidence is not None or source is not None:
                raise AnalysisOutputError()
            reviewed.append({
                "skill": actual.skill,
                "classification": actual.classification,
                "source_section": None,
                "evidence_resolves_to_selected_resume": False,
            })
            continue
        selected_chunk = next(
            (
                chunk for chunk in chunks
                if source is not None and chunk.id == source.chunk_id
            ),
            None,
        )
        if (
            source is None
            or selected_chunk is None
            or source.document_id != resume_id
            or source.filename != case["resume_filename"]
            or source.section != expected_item["section"]
            or source.section_type != expected_item["section_type"]
            or actual.evidence is None
            or actual.evidence not in selected_chunk.text
            or expected_item["evidence"] not in actual.evidence
            or selected_chunk.document_id != resume_id
        ):
            raise AnalysisOutputError()
        if expected_item["section_type"] != "professional_experience":
            if actual.classification == "full":
                raise AnalysisOutputError()
        reviewed.append({
            "skill": actual.skill,
            "classification": actual.classification,
            "source_section": source.section,
            "evidence_resolves_to_selected_resume": True,
        })
    return reviewed


def execute_cases(
    cases: list[dict[str, Any]],
    provider: LLMProvider,
    plan: dict[str, Any],
) -> dict[str, Any]:
    _validate_fixture(cases)
    try:
        _validate_execution_plan(plan)
    except ValueError:
        return {
            "status": "BLOCKED",
            "cases": [],
            "blockers": ["Local plan does not pass its fixed-scope and budget checks."],
        }

    tracked = _SingleAnalysisProvider(provider)
    case_reports = []
    input_total = 0
    output_total = 0
    attempted = 0
    for index, (external_id, fixture_id) in enumerate(APPROVED_CASES):
        case = cases[index]
        if case["id"] != fixture_id:
            raise ValueError("Fixture order changed after preflight.")
        planned_remaining = sum(
            item["estimated_input_tokens"]
            for item in plan["input_budget"]["per_case"][index:]
        )
        if input_total + planned_remaining > MAX_INPUT_TOKENS_TOTAL:
            return _execution_report(
                case_reports, attempted, input_total, output_total,
                "Aggregate input budget would be exceeded before the next request.",
            )
        if (
            output_total + MAX_OUTPUT_TOKENS_PER_REQUEST
            > MAX_OUTPUT_TOKENS_TOTAL
        ):
            return _execution_report(
                case_reports, attempted, input_total, output_total,
                "Aggregate output budget would be exceeded before the next request.",
            )

        resume_id = f"live-resume-{external_id}"
        job_id = f"live-job-{external_id}"
        chunks = chunk_text(
            [(None, case["resume"])],
            resume_id,
            DocumentType.RESUME,
            owner_id="synthetic-five-case-validation",
            filename=case["resume_filename"],
        )
        before_calls = tracked.calls
        tracked.begin_case()
        attempted += 1
        try:
            analysis = analyze_documents(
                tracked,
                case["resume"],
                case["job"],
                resume_id,
                job_id,
                evidence_chunks=chunks,
                evidence_owner_id="synthetic-five-case-validation",
                evidence_filename=case["resume_filename"],
                job_filename=case["job_filename"],
            )
            if tracked.calls != before_calls + 1 or tracked.last_result is None:
                raise AnalysisOutputError()
            usage = tracked.last_result
            if (
                usage.http_status_code != 200
                or usage.stop_reason not in {"end_turn", "stop_sequence"}
                or type(usage.input_tokens) is not int
                or type(usage.output_tokens) is not int
                or usage.input_tokens < 0
                or usage.output_tokens < 0
                or usage.input_tokens > MAX_INPUT_TOKENS_PER_CASE
                or usage.output_tokens > MAX_OUTPUT_TOKENS_PER_REQUEST
            ):
                raise AnalysisOutputError()
            reviewed = _validate_analysis(
                case, analysis, chunks, resume_id, job_id
            )
            if (
                input_total + usage.input_tokens > MAX_INPUT_TOKENS_TOTAL
                or output_total + usage.output_tokens > MAX_OUTPUT_TOKENS_TOTAL
            ):
                raise AnalysisOutputError()
        except (AnalysisOutputError, ProviderError, ValueError) as error:
            return _execution_report(
                case_reports,
                attempted,
                input_total,
                output_total,
                "Case failed validation; stopped without retry or fallback.",
                failed_case_id=external_id,
                failure_type=type(error).__name__,
            )

        input_total += usage.input_tokens
        output_total += usage.output_tokens
        case_reports.append({
            "case_id": external_id,
            "provider": "Amazon Bedrock",
            "model": MODEL_ID,
            "region": REGION,
            "api_outcome": "HTTP 200",
            "stop_reason": usage.stop_reason,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "latency_ms": usage.latency_ms,
            "classification_results": reviewed,
            "grounding_review": "Automated checks passed; human semantic review required.",
            "estimated_request_cost_usd": str(
                _estimated_cost(usage.input_tokens, usage.output_tokens)
            ),
        })

    return _execution_report(
        case_reports, attempted, input_total, output_total, None
    )


def _execution_report(
    case_reports: list[dict[str, Any]],
    attempted: int,
    input_total: int,
    output_total: int,
    blocker: str | None,
    *,
    failed_case_id: str | None = None,
    failure_type: str | None = None,
) -> dict[str, Any]:
    return {
        "status": "PASS_AUTOMATED" if blocker is None else "FAIL_STOPPED",
        "cases": case_reports,
        "analysis_requests_attempted": attempted,
        "chat_requests_attempted": 0,
        "retries": 0,
        "failed_case_id": failed_case_id,
        "failure_type": failure_type,
        "aggregate_input_tokens": input_total,
        "aggregate_output_tokens": output_total,
        "blocker": blocker,
        "false_positives": 0 if blocker is None else None,
        "false_negatives": 0 if blocker is None else None,
    }


def run_validation(
    cases: list[dict[str, Any]],
    settings: Settings,
    *,
    aws_preflight: Callable[[Settings], dict[str, Any]] = run_aws_preflight,
    provider_factory: Callable[[Settings], LLMProvider] | None = None,
) -> dict[str, Any]:
    plan = build_execution_plan(cases)
    if plan["status"] != "READY_FOR_AWS_PREFLIGHT":
        return {"status": "BLOCKED", "preflight": plan, "cases": []}

    aws_checks = aws_preflight(settings)
    checks = aws_checks.get("checks")
    if (
        aws_checks.get("blockers")
        or not isinstance(checks, dict)
        or set(checks) != REQUIRED_AWS_CHECKS
        or not all(checks.values())
    ):
        return {
            "status": "BLOCKED",
            "preflight": plan,
            "aws_preflight": aws_checks,
            "cases": [],
        }
    if provider_factory is None:
        raise ValueError("A fixed Bedrock provider factory is required.")
    provider = provider_factory(settings)
    if not isinstance(provider, BedrockProvider) or (
        provider.model_id != MODEL_ID
        or provider.region != REGION
        or provider.max_attempts != 1
        or provider.max_output_tokens != MAX_OUTPUT_TOKENS_PER_REQUEST
    ):
        return {
            "status": "BLOCKED",
            "preflight": plan,
            "aws_preflight": {
                "checks": checks if isinstance(checks, dict) else {},
                "profile_source": aws_checks.get("profile_source"),
            },
            "cases": [],
            "blockers": ["Provider is not the fixed, one-attempt Bedrock provider."],
        }
    execution = execute_cases(cases, provider, plan)
    return {
        "status": execution["status"],
        "preflight": plan,
        "aws_preflight": {
            "checks": checks,
            "profile_source": aws_checks.get("profile_source"),
        },
        "execution": execution,
    }


def _build_live_provider(settings: Settings) -> LLMProvider:
    boto3.setup_default_session(profile_name=AWS_PROFILE)
    provider = BedrockProvider(
        settings,
        max_attempts=1,
        timeout_seconds=60,
        max_output_tokens=MAX_OUTPUT_TOKENS_PER_REQUEST,
    )
    if (
        provider.model_id != MODEL_ID
        or provider.region != REGION
        or provider.max_attempts != 1
        or provider.max_output_tokens != MAX_OUTPUT_TOKENS_PER_REQUEST
    ):
        raise ValueError("Live provider does not match the fixed authorization.")
    return provider


def _fixed_settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_provider="bedrock",
        aws_region=REGION,
        bedrock_model_id=MODEL_ID,
        bedrock_max_attempts=1,
        bedrock_timeout_seconds=60,
        bedrock_max_output_tokens=MAX_OUTPUT_TOKENS_PER_REQUEST,
        bedrock_temperature=0,
    )


def main() -> int:
    cases = load_approved_fixture()
    settings = _fixed_settings()
    result = run_validation(
        cases,
        settings,
        provider_factory=_build_live_provider,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS_AUTOMATED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
