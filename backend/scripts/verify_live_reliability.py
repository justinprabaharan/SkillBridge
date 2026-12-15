"""Bounded live reliability verification for chat validation and repair.

    python -m scripts.verify_live_reliability --execute-live

Uses the dedicated RAG database on 127.0.0.1:5435/skillbridge_rag_test and AWS
credentials from the normal chain.  Synthetic data only.  Every provider request
counts against a hard ceiling.  Reports first-try successes, repaired successes
and final rejections separately; it never substitutes mock output.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import boto3  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import app.main as api  # noqa: E402
from app.chat import ChatOutputError, ChatService  # noqa: E402
from app.config import Settings  # noqa: E402
from app.database import create_database_engine, verify_integration_database  # noqa: E402
from app.providers import BedrockProvider, GenerationResult  # noqa: E402

REQUEST_CEILING = 34
REGION = "ap-southeast-2"
MODEL_ID = "amazon.nova-lite-v1:0"
EMBEDDING_MODEL_ID = "amazon.titan-embed-text-v2:0"
PILOT_DATABASE = (5435, "skillbridge_rag_test")
DEMO_DATA = BACKEND_ROOT.parent / "demo-data"

DEMO_RESUME = (DEMO_DATA / "sample-resume.txt").read_bytes()
DEMO_JOB = (DEMO_DATA / "sample-job.txt").read_bytes()
CONFLICT_RESUME = b"""Jordan Example

Professional Experience
Built AWS Lambda services for production shipment tracking.

Professional Experience
No AWS experience is claimed in this alternate passage.
"""
CONFLICT_JOB = b"""Platform Engineer

Requirements
AWS cloud experience.
"""

SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "name": "demo",
        "resume": DEMO_RESUME,
        "job": DEMO_JOB,
        "questions": (
            (
                "citation_correctness",
                "Which resume passage mentions AWS services?",
                "valid_citation",
            ),
            (
                "grounded_alignment",
                "How does the candidate's AWS experience align with this job?",
                "grounded",
            ),
            (
                "multi_turn_follow_up",
                "Which resume passage shows FastAPI experience?",
                "valid_citation",
            ),
            (
                "unsupported_abstention",
                "Does the candidate have quantum chemistry experience?",
                "abstain",
            ),
        ),
    },
    {
        "name": "conflicting",
        "resume": CONFLICT_RESUME,
        "job": CONFLICT_JOB,
        "questions": (
            (
                "conflicting_evidence",
                "Does the candidate have AWS experience?",
                "observe_conflict",
            ),
        ),
    },
)


class Ledger:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.entries: list[dict[str, Any]] = []
        self.purpose = "setup"

    def call(self, kind: str, model_id: str, invoke: Any) -> Any:
        if len(self.entries) >= self.limit:
            raise RuntimeError("Live verification request ceiling reached.")
        entry = {
            "request": len(self.entries) + 1,
            "purpose": self.purpose,
            "kind": kind,
            "model": model_id,
            "outcome": "failed",
        }
        self.entries.append(entry)
        result = invoke()
        entry.update(
            {
                "outcome": "success",
                "input_tokens": getattr(result, "input_tokens", None),
                "output_tokens": getattr(result, "output_tokens", None),
                "latency_ms": getattr(result, "latency_ms", None),
            }
        )
        return result


def build_settings() -> Settings:
    configured = Settings(_env_file=None).postgres_integration_test_database_url  # type: ignore[call-arg]
    if configured is None:
        raise SystemExit("POSTGRES_INTEGRATION_TEST_DATABASE_URL is required.")
    url = verify_integration_database(configured)
    if (url.port, url.database) != PILOT_DATABASE:
        raise SystemExit("Live verification only uses 127.0.0.1:5435/skillbridge_rag_test.")
    return Settings.model_validate(
        {
            "_env_file": None,
            "llm_provider": "bedrock",
            "aws_region": REGION,
            "bedrock_model_id": MODEL_ID,
            "embedding_model_id": EMBEDDING_MODEL_ID,
            "embedding_dimensions": 1024,
            "embedding_live_execution_enabled": True,
            "document_store": "postgres",
            "database_url": configured,
            "retrieval_mode": "hybrid",
            "llm_repair_enabled": True,
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-live", action="store_true")
    arguments = parser.parse_args()
    if not arguments.execute_live:
        raise SystemExit("Dry run only; pass --execute-live to call Bedrock.")
    try:
        boto3.client("sts", region_name=REGION).get_caller_identity()
    except Exception as exc:  # noqa: BLE001 - reported, not swallowed
        raise SystemExit(
            f"AWS credentials are unavailable ({type(exc).__name__}); no call made."
        ) from exc

    settings = build_settings()
    ledger = Ledger(REQUEST_CEILING)
    provider = BedrockProvider(settings)
    original_generate = BedrockProvider.generate
    original_answer = ChatService.answer
    records: list[dict[str, Any]] = []
    raw_by_purpose: dict[str, list[str]] = {}

    def counted_generate(
        self: BedrockProvider, system: str, user: str
    ) -> GenerationResult:
        result = ledger.call(
            "generation", self.model_id, lambda: original_generate(self, system, user)
        )
        # Synthetic data only; kept in this process and written to the report.
        raw_by_purpose.setdefault(ledger.purpose, []).append(result.text)
        return result

    def recording_answer(
        self: ChatService,
        request: Any,
        resume: Any,
        job: Any,
        evidence: list[Any],
        source_search: Any = None,
    ) -> Any:
        record: dict[str, Any] = {
            "purpose": ledger.purpose,
            "scenario": current_scenario,
            "question_name": current_question,
            "repair": None,
            "rejected": None,
        }
        try:
            answer = original_answer(self, request, resume, job, evidence, source_search)
            record["repair"] = answer.repair
            records.append(record)
            return answer
        except ChatOutputError as exc:
            record["rejected"] = str(exc)
            records.append(record)
            raise

    setattr(BedrockProvider, "generate", counted_generate)
    setattr(ChatService, "answer", recording_answer)
    original_settings = api.settings
    original_provider = api.provider
    api.settings = settings
    api.provider = provider
    engine = create_database_engine(settings.database_url)
    report: dict[str, Any] = {"scenarios": {}, "ledger": ledger.entries}
    current_scenario = ""
    current_question = ""
    try:
        application = api.create_app()

        async def loopback(scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] == "http":
                scope = {**scope, "client": ("127.0.0.1", 50000)}
            await application(scope, receive, send)

        with TestClient(loopback) as client:
            for scenario in SCENARIOS:
                owner = f"live-reliability-{uuid4()}"
                headers = {"X-Development-User": owner}
                current_scenario = scenario["name"]
                ledger.purpose = f"{scenario['name']}:upload"
                resume = client.post(
                    "/api/documents/resume",
                    headers=headers,
                    files={"file": ("resume.txt", scenario["resume"])},
                ).json()
                job = client.post(
                    "/api/documents/jobs",
                    headers=headers,
                    files={"file": ("job.txt", scenario["job"])},
                ).json()
                ledger.purpose = f"{scenario['name']}:analysis"
                analysis = client.post(
                    f"/api/analysis/{job['id']}",
                    headers=headers,
                    params={"resume_id": resume["id"]},
                )
                scenario_report: dict[str, Any] = {
                    "analysis_status": analysis.status_code,
                    "analysis_summary": (
                        [
                            {
                                "skill": item.get("skill"),
                                "classification": item.get("classification"),
                                "explanation": item.get("explanation"),
                            }
                            for item in analysis.json().get("requirements", [])
                        ]
                        if analysis.status_code == 200
                        else None
                    ),
                    "questions": {},
                }
                report["scenarios"][scenario["name"]] = scenario_report
                if analysis.status_code != 200:
                    scenario_report["analysis_detail"] = analysis.json()
                    with engine.begin() as connection:
                        connection.execute(
                            text("DELETE FROM documents WHERE owner_id = :owner"),
                            {"owner": owner},
                        )
                    continue
                for question_name, question, expectation in scenario["questions"]:
                    current_question = question_name
                    ledger.purpose = f"{scenario['name']}:{question_name}"
                    response = client.post(
                        "/api/chat",
                        headers=headers,
                        json={
                            "question": question,
                            "resume_id": resume["id"],
                            "job_id": job["id"],
                            "analysis": analysis.json(),
                        },
                    )
                    body = response.json() if response.status_code == 200 else {}
                    evidence_ids = [
                        item["chunk_id"] for item in body.get("evidence", [])
                    ]
                    cited_ids = body.get("cited_chunk_ids", [])
                    if expectation == "valid_citation":
                        passed = (
                            response.status_code == 200
                            and bool(cited_ids)
                            and set(cited_ids) <= set(evidence_ids)
                        )
                    elif expectation == "grounded":
                        passed = response.status_code == 200 and bool(
                            body.get("answer")
                        )
                    elif expectation == "abstain":
                        retrieval = body.get("retrieval") or {}
                        passed = (
                            response.status_code == 200
                            and not cited_ids
                            and retrieval.get("relevance_status")
                            in {"uncertain", "none"}
                        )
                    else:
                        passed = None  # observed only; requires human review
                    scenario_report["questions"][question_name] = {
                        "question": question,
                        "expectation": expectation,
                        "status": response.status_code,
                        "detail": (
                            body.get("detail")
                            if response.status_code != 200
                            else None
                        ),
                        "answer": body.get("answer"),
                        "evidence_count": len(evidence_ids),
                        "cited_chunk_ids": cited_ids,
                        "citations_subset_of_evidence": set(cited_ids)
                        <= set(evidence_ids),
                        "retrieval": body.get("retrieval"),
                        "raw_outputs": raw_by_purpose.get(ledger.purpose, []),
                        "check": "OBSERVED" if passed is None else ("PASS" if passed else "FAIL"),
                    }
                with engine.connect() as connection:
                    scenario_report["stored_chunks"] = connection.execute(
                        text(
                            "SELECT count(*) FROM document_chunks c "
                            "JOIN document_versions dv ON dv.id = c.document_version_id "
                            "JOIN documents d ON d.id = dv.document_id "
                            "WHERE d.owner_id = :owner"
                        ),
                        {"owner": owner},
                    ).scalar_one()
                with engine.begin() as connection:
                    connection.execute(
                        text("DELETE FROM documents WHERE owner_id = :owner"),
                        {"owner": owner},
                    )
    finally:
        engine.dispose()
        setattr(BedrockProvider, "generate", original_generate)
        setattr(ChatService, "answer", original_answer)
        api.settings = original_settings
        api.provider = original_provider

    chat_generations = [
        entry
        for entry in ledger.entries
        if entry["kind"] == "generation"
        and not entry["purpose"].endswith(":analysis")
    ]
    first_try = [record for record in records if record["rejected"] is None and record["repair"] is None]
    repaired = [record for record in records if record["repair"] is not None]
    rejected = [record for record in records if record["rejected"] is not None]
    report["summary"] = {
        "provider_requests": len(ledger.entries),
        "request_ceiling": REQUEST_CEILING,
        "chat_requests": len(records),
        "chat_generations_attempted": len(chat_generations),
        "first_try_successes": len(first_try),
        "repaired_successes": len(repaired),
        "final_rejections": len(rejected),
        "generation_input_tokens": sum(
            entry.get("input_tokens") or 0 for entry in ledger.entries
        ),
        "generation_output_tokens": sum(
            entry.get("output_tokens") or 0 for entry in ledger.entries
        ),
        "checks": {
            name: value["check"]
            for scenario in report["scenarios"].values()
            for name, value in scenario.get("questions", {}).items()
        },
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
