"""Offline-only validation of the separately proposed five-case synthetic scope."""

import json
import sys
from pathlib import Path
from typing import Any


BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_ROOT.parent
DATASET = BACKEND_ROOT / "tests" / "fixtures" / "synthetic_five_case_grounding.json"
APPROVED_CASE_IDS = (
    "professional-pair",
    "aws-project-only",
    "skills-only",
    "python-professional-only",
    "neither-demonstrated",
)

# These are the existing three-case runner's aggregate limits; this preflight
# intentionally does not enlarge them for the proposed five-case scope.
MAX_ANALYSIS_REQUESTS = 3
MAX_INPUT_TOKENS = 8000
MAX_INPUT_TOKENS_PER_CASE = 4000
MAX_OUTPUT_TOKENS_PER_REQUEST = 1024
MAX_OUTPUT_TOKENS_TOTAL = 3072
PLANNED_ANALYSIS_REQUESTS_PER_CASE = 1
PLANNED_CHAT_REQUESTS = 0
PLANNED_RETRIES = 0

sys.path.insert(0, str(BACKEND_ROOT))

from app.analysis import SYSTEM_PROMPT, analyze_documents  # noqa: E402
from app.ingestion import chunk_text  # noqa: E402
from app.models import DocumentType  # noqa: E402
from app.providers import GenerationResult, LLMProvider  # noqa: E402


class _PromptCaptured(Exception):
    pass


class _PromptCaptureProvider(LLMProvider):
    def __init__(self) -> None:
        self.prompts: list[tuple[str, str]] = []

    def generate(self, _system_prompt: str, _user_prompt: str) -> GenerationResult:
        if self.prompts:
            raise RuntimeError("Preflight attempted more than one local capture.")
        self.prompts.append((_system_prompt, _user_prompt))
        raise _PromptCaptured


def _load_cases() -> list[dict[str, Any]]:
    cases = json.loads(DATASET.read_text(encoding="utf-8"))
    if not isinstance(cases, list):
        raise ValueError("Five-case dataset must be a JSON array.")
    return cases


def _validate_cases(cases: list[dict[str, Any]]) -> None:
    case_ids = [case.get("id") for case in cases]
    if tuple(case_ids) != APPROVED_CASE_IDS:
        raise ValueError(
            "Preflight accepts exactly the five allowlisted case IDs in their "
            "declared order; unexpected, missing, duplicate, or reordered cases are rejected."
        )
    for case in cases:
        if not all(
            isinstance(case.get(field), str) and case[field]
            for field in ("resume", "job", "resume_filename", "job_filename")
        ):
            raise ValueError(f"Synthetic case {case['id']} has invalid input fields.")


def _capture_prompt(case: dict[str, Any]) -> str:
    resume_id = f"preflight-resume-{case['id']}"
    job_id = f"preflight-job-{case['id']}"
    chunks = chunk_text(
        [(None, case["resume"])],
        resume_id,
        DocumentType.RESUME,
        owner_id="synthetic-preflight",
        filename=case["resume_filename"],
    )
    if not chunks:
        raise ValueError(f"Synthetic case {case['id']} produced no resume chunks.")
    provider = _PromptCaptureProvider()
    try:
        analyze_documents(
            provider,
            case["resume"],
            case["job"],
            resume_id,
            job_id,
            evidence_chunks=chunks,
            evidence_owner_id="synthetic-preflight",
            evidence_filename=case["resume_filename"],
            job_filename=case["job_filename"],
        )
    except _PromptCaptured:
        pass
    else:
        raise RuntimeError("Analysis prompt capture did not stop as expected.")
    if len(provider.prompts) != 1 or provider.prompts[0][0] != SYSTEM_PROMPT:
        raise RuntimeError("Preflight did not capture exactly one analysis prompt.")
    return provider.prompts[0][1]


def _estimate_input_tokens(prompt: str) -> tuple[int, int]:
    input_bytes = len(prompt.encode("utf-8"))
    return input_bytes, (input_bytes * 3 + 7) // 8


def _build_report(
    cases: list[dict[str, Any]],
    estimates: dict[str, tuple[int, int]],
) -> dict[str, Any]:
    _validate_cases(cases)
    if set(estimates) != set(APPROVED_CASE_IDS):
        raise ValueError("Preflight requires one estimate for every allowlisted case.")
    estimates_by_case = [
        {
            "case_id": case_id,
            "utf8_input_bytes": estimates[case_id][0],
            "estimated_input_tokens": estimates[case_id][1],
            "maximum_output_tokens": MAX_OUTPUT_TOKENS_PER_REQUEST,
        }
        for case_id in APPROVED_CASE_IDS
    ]
    aggregate_input_tokens = sum(
        item["estimated_input_tokens"] for item in estimates_by_case
    )
    maximum_planned_output_tokens = (
        len(APPROVED_CASE_IDS) * MAX_OUTPUT_TOKENS_PER_REQUEST
    )
    blockers: list[str] = []
    for item in estimates_by_case:
        if item["estimated_input_tokens"] > MAX_INPUT_TOKENS_PER_CASE:
            blockers.append(
                f"Estimated input for {item['case_id']} exceeds the unchanged "
                f"{MAX_INPUT_TOKENS_PER_CASE}-token per-case limit."
            )
    if aggregate_input_tokens > MAX_INPUT_TOKENS:
        blockers.append(
            f"Estimated aggregate input exceeds the unchanged {MAX_INPUT_TOKENS}-token limit."
        )
    if len(APPROVED_CASE_IDS) > MAX_ANALYSIS_REQUESTS:
        blockers.append(
            f"Five planned analyses exceed the unchanged {MAX_ANALYSIS_REQUESTS}-request limit."
        )
    if maximum_planned_output_tokens > MAX_OUTPUT_TOKENS_TOTAL:
        blockers.append(
            "Five per-request output caps exceed the unchanged "
            f"{MAX_OUTPUT_TOKENS_TOTAL}-token aggregate output limit."
        )
    return {
        "mode": "offline-preflight-only",
        "status": "BLOCKED" if blockers else "WITHIN_CONFIGURED_LIMITS",
        "live_execution_enabled": False,
        "live_execution_authorized": False,
        "approved_case_ids": list(APPROVED_CASE_IDS),
        "selected_case_ids": [case["id"] for case in cases],
        "planned_requests": {
            "analysis_requests_per_case": PLANNED_ANALYSIS_REQUESTS_PER_CASE,
            "analysis_request_count": len(cases) * PLANNED_ANALYSIS_REQUESTS_PER_CASE,
            "chat_request_count": PLANNED_CHAT_REQUESTS,
            "retries": PLANNED_RETRIES,
            "stop_after_first_failure": True,
            "maximum_configured_analysis_requests": MAX_ANALYSIS_REQUESTS,
        },
        "input_token_estimation": {
            "method": "ceil(UTF-8 analysis prompt bytes * 3/8)",
            "exact_model_tokenizer": False,
            "limitation": "Heuristic only; actual Nova Lite tokenization may differ.",
            "per_case": estimates_by_case,
            "estimated_aggregate_tokens": aggregate_input_tokens,
            "maximum_per_case_tokens": MAX_INPUT_TOKENS_PER_CASE,
            "maximum_aggregate_tokens": MAX_INPUT_TOKENS,
        },
        "output_token_budget": {
            "maximum_per_analysis_request": MAX_OUTPUT_TOKENS_PER_REQUEST,
            "maximum_aggregate_tokens": MAX_OUTPUT_TOKENS_TOTAL,
            "five_case_worst_case_tokens": maximum_planned_output_tokens,
        },
        "blockers": blockers,
        "report_contains_document_text": False,
    }


def build_preflight_report(cases: list[dict[str, Any]]) -> dict[str, Any]:
    _validate_cases(cases)
    estimates = {
        case["id"]: _estimate_input_tokens(_capture_prompt(case))
        for case in cases
    }
    return _build_report(cases, estimates)


def main() -> int:
    report = build_preflight_report(_load_cases())
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "WITHIN_CONFIGURED_LIMITS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
