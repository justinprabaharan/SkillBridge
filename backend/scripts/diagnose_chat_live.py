"""Bounded live diagnostic for rejected chat generations.

This is a *diagnostic*, not an evaluation.  It records the raw provider output
(synthetic data only) so a rejection can be attributed to a specific defect:
citation IDs outside the retrieved set, paraphrased anchors, schema errors, or
absence-scope violations.

    python -m scripts.diagnose_chat_live --execute-live

Requires the dedicated RAG database on 127.0.0.1:5435/skillbridge_rag_test and
AWS credentials from the normal chain.  Every provider request counts against a
hard ceiling.  The raw output is printed only to this process's stdout and is
never written to application logs.
"""

import argparse
import json
import re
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

REQUEST_CEILING = 30
REGION = "ap-southeast-2"
MODEL_ID = "amazon.nova-lite-v1:0"
EMBEDDING_MODEL_ID = "amazon.titan-embed-text-v2:0"
PILOT_DATABASE = (5435, "skillbridge_rag_test")
DEMO_DATA = BACKEND_ROOT.parent / "demo-data"

RESUME = b"""Jordan Example

Professional Experience
Backend Engineer, Acme Logistics, 2019-2023
Built and operated REST APIs in Python with FastAPI for shipment tracking.
Deployed services on Amazon Web Services using EC2 and S3.

Education
BSc Computer Science, Example University.
"""
JOB = b"""Backend Engineer

Requirements
Python and FastAPI experience building production APIs.
AWS cloud experience.
Kubernetes experience is preferred.
"""
if (DEMO_DATA / "sample-resume.txt").exists():
    RESUME = (DEMO_DATA / "sample-resume.txt").read_bytes()
if (DEMO_DATA / "sample-job.txt").exists():
    JOB = (DEMO_DATA / "sample-job.txt").read_bytes()
QUESTIONS = (
    ("alignment", "How does the candidate's AWS experience align with this job?"),
    ("attribution", "Which resume passage mentions AWS services?"),
)

_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


class Ledger:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.entries: list[dict[str, Any]] = []

    def count(self, kind: str, model_id: str) -> int:
        if len(self.entries) >= self.limit:
            raise RuntimeError("Diagnostic request ceiling reached.")
        self.entries.append({"kind": kind, "model": model_id, "outcome": "failed"})
        return len(self.entries) - 1

    def finish(self, index: int, result: Any) -> None:
        self.entries[index].update(
            {
                "outcome": "success",
                "input_tokens": getattr(result, "input_tokens", None),
                "output_tokens": getattr(result, "output_tokens", None),
                "latency_ms": getattr(result, "latency_ms", None),
            }
        )


def build_settings() -> Settings:
    configured = Settings(_env_file=None).postgres_integration_test_database_url  # type: ignore[call-arg]
    if configured is None:
        raise SystemExit("POSTGRES_INTEGRATION_TEST_DATABASE_URL is required.")
    url = verify_integration_database(configured)
    if (url.port, url.database) != PILOT_DATABASE:
        raise SystemExit("The diagnostic only uses 127.0.0.1:5435/skillbridge_rag_test.")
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
    owner = f"chat-diagnostic-{uuid4()}"
    headers = {"X-Development-User": owner}
    ledger = Ledger(REQUEST_CEILING)
    provider = BedrockProvider(settings)
    captured: dict[str, Any] = {}
    original_generate = BedrockProvider.generate
    original_answer = ChatService.answer

    def recording_generate(self: BedrockProvider, system: str, user: str) -> GenerationResult:
        index = ledger.count("generation", self.model_id)
        result = original_generate(self, system, user)
        ledger.finish(index, result)
        captured.setdefault("generations", []).append(result.text)
        return result

    def recording_answer(
        self: ChatService,
        request: Any,
        resume: Any,
        job: Any,
        evidence: list[Any],
        source_search: Any = None,
    ) -> Any:
        captured["evidence_ids"] = [item.chunk_id for item in evidence]
        captured["evidence_quotes"] = [item.quote for item in evidence]
        try:
            return original_answer(self, request, resume, job, evidence, source_search)
        except ChatOutputError as exc:
            captured["error"] = str(exc)
            raise

    setattr(BedrockProvider, "generate", recording_generate)
    setattr(ChatService, "answer", recording_answer)
    original_settings = api.settings
    original_provider = api.provider
    api.settings = settings
    api.provider = provider
    engine = create_database_engine(settings.database_url)
    report: dict[str, Any] = {"questions": {}, "ledger": ledger.entries}
    try:
        application = api.create_app()

        async def loopback(scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] == "http":
                scope = {**scope, "client": ("127.0.0.1", 50000)}
            await application(scope, receive, send)

        with TestClient(loopback) as client:
            resume = client.post(
                "/api/documents/resume",
                headers=headers,
                files={"file": ("resume.txt", RESUME)},
            ).json()
            job = client.post(
                "/api/documents/jobs",
                headers=headers,
                files={"file": ("job.txt", JOB)},
            ).json()
            analysis = client.post(
                f"/api/analysis/{job['id']}",
                headers=headers,
                params={"resume_id": resume["id"]},
            )
            report["analysis_status"] = analysis.status_code
            if analysis.status_code != 200:
                report["analysis"] = analysis.json()
                print(json.dumps(report, indent=2))
                return
            for name, question in QUESTIONS:
                captured.clear()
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
                raw = captured.get("generations", [])
                cited: list[str] = []
                parsed: dict[str, Any] | None = None
                if raw:
                    match = _JSON_OBJECT.search(raw[-1])
                    if match:
                        try:
                            parsed = json.loads(match.group(0))
                        except json.JSONDecodeError:
                            parsed = None
                if isinstance(parsed, dict):
                    cited = [
                        chunk_id
                        for claim in parsed.get("claims", [])
                        if isinstance(claim, dict)
                        for chunk_id in claim.get("source_chunk_ids", [])
                        if isinstance(chunk_id, str)
                    ]
                evidence_ids = captured.get("evidence_ids", [])
                report["questions"][name] = {
                    "question": question,
                    "status": response.status_code,
                    "detail": (
                        response.json().get("detail")
                        if response.status_code != 200
                        else None
                    ),
                    "validation_error": captured.get("error"),
                    "evidence_ids": evidence_ids,
                    "analysis_chunk_ids": [
                        item.get("evidence_source", {}).get("chunk_id")
                        for item in analysis.json().get("requirements", [])
                        if item.get("evidence_source")
                    ],
                    "model_cited_ids": cited,
                    "model_cited_ids_outside_evidence": [
                        chunk_id for chunk_id in cited if chunk_id not in evidence_ids
                    ],
                    "model_cited_ids_inside_evidence": [
                        chunk_id for chunk_id in cited if chunk_id in evidence_ids
                    ],
                    "model_json": parsed,
                    "raw_output": raw[-1] if raw else None,
                    "answer": (
                        response.json().get("answer")
                        if response.status_code == 200
                        else None
                    ),
                }
    finally:
        try:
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

    report["requests"] = len(ledger.entries)
    report["request_ceiling"] = REQUEST_CEILING
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
