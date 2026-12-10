"""Bounded live Bedrock pilot for hybrid retrieval and grounded chat.

Run from `backend` only after the offline and PostgreSQL suites pass:

    python -m scripts.run_rag_pilot --execute-live

Requires POSTGRES_INTEGRATION_TEST_DATABASE_URL for the dedicated RAG database
(127.0.0.1:5435/skillbridge_rag_test) and AWS credentials from the normal chain
(for example AWS_PROFILE). Live execution is enabled only inside this process.
Every provider request, including failures, counts against a hard ceiling.
"""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import boto3  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import app.main as api  # noqa: E402
from app.config import Settings  # noqa: E402
from app.database import create_database_engine, verify_integration_database  # noqa: E402
from app.embeddings import (  # noqa: E402
    EmbeddingProviderError,
    EmbeddingResult,
    TitanTextEmbeddingsV2Provider,
)
from app.ingestion import ChunkingConfig, chunk_text, extract_document  # noqa: E402
from app.models import DocumentType  # noqa: E402
from app.providers import BedrockProvider, GenerationResult, ProviderError  # noqa: E402

REQUEST_CEILING = 20
PLANNED_CHAT_QUESTIONS = 5
PILOT_REGION = "ap-southeast-2"
PILOT_MODEL_ID = "amazon.nova-lite-v1:0"
PILOT_EMBEDDING_MODEL_ID = "amazon.titan-embed-text-v2:0"
PILOT_DATABASE = (5435, "skillbridge_rag_test")
# USD per million tokens; Nova Lite as recorded in docs/evaluation.md, Titan from public list pricing.
NOVA_LITE_PRICE = (0.063, 0.252)
TITAN_V2_PRICE_PER_MILLION = 0.02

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
Cloud infrastructure experience on a major cloud provider.
Kubernetes experience is preferred.
"""
SEMANTIC_QUESTION = "Does the candidate have cloud infrastructure experience?"
QUESTIONS = (
    ("grounded_relevant", "Which cloud services are named in the resume?"),
    # The same question runs twice so repeat retrieval compares identical inputs.
    ("semantic_paraphrase", SEMANTIC_QUESTION),
    ("insufficient_evidence", "Does the candidate have quantum chemistry experience?"),
    ("source_attribution", "Which resume passage shows FastAPI experience?"),
    ("repeat_stability", SEMANTIC_QUESTION),
)
ABSTENTION_LANGUAGE = re.compile(
    r"not (?:evidenced|mentioned|found|stated|supported)"
    r"|no evidence|no sufficiently relevant evidence"
    r"|could not be verified as relevant|cannot answer reliably"
    r"|does not (?:mention|contain|provide|show|support)"
    r"|insufficient|uncertain",
    re.IGNORECASE,
)


def is_abstention(result: dict[str, Any]) -> bool:
    """Prefer structured retrieval state; use wording only as a fallback."""
    if result.get("status", 200) != 200:
        return False
    retrieval = result.get("retrieval")
    if isinstance(retrieval, dict):
        if retrieval.get("insufficient_evidence") is True:
            return True
        if retrieval.get("relevance_status") in {"none", "uncertain"}:
            return True
    if not result.get("cited_chunk_ids"):
        return True
    return bool(ABSTENTION_LANGUAGE.search(result.get("answer") or ""))


def retrieval_signature(result: dict[str, Any]) -> tuple[Any, ...]:
    """Identities and ranking inputs that must survive a repeated retrieval."""
    retrieval = result.get("retrieval") or {}
    return (
        result.get("status"),
        tuple(result.get("evidence_chunk_ids") or ()),
        tuple(
            (item.get("document_id"), item.get("chunk_id"))
            for item in result.get("evidence") or ()
        ),
        retrieval.get("lexical_candidates"),
        retrieval.get("vector_candidates"),
        retrieval.get("unembedded_chunks"),
        retrieval.get("relevance_status"),
        retrieval.get("insufficient_evidence"),
    )


class BudgetExhausted(ProviderError, EmbeddingProviderError):
    """The request ceiling was reached; no further call is made."""


class RequestLedger:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.purpose = "preflight"
        self.entries: list[dict[str, Any]] = []

    def call(self, kind: str, model_id: str, invoke: Callable[[], Any]) -> Any:
        if len(self.entries) >= self.limit:
            raise BudgetExhausted("The request ceiling was reached.")
        entry: dict[str, Any] = {
            "request": len(self.entries) + 1,
            "purpose": self.purpose,
            "kind": kind,
            "model": model_id,
            "outcome": "failed",
            "latency_ms": None,
            "input_tokens": None,
            "output_tokens": None,
        }
        self.entries.append(entry)
        try:
            result = invoke()
        except Exception as exc:
            entry["outcome"] = f"error:{type(exc).__name__}"
            raise
        entry["outcome"] = "success"
        entry["latency_ms"] = result.latency_ms
        entry["input_tokens"] = result.input_tokens
        entry["output_tokens"] = getattr(result, "output_tokens", None)
        return result

    @property
    def exhausted(self) -> bool:
        return len(self.entries) >= self.limit


def install_ledger(
    ledger: RequestLedger,
    *,
    generate: Callable[..., GenerationResult],
    embed: Callable[..., EmbeddingResult],
) -> None:
    def counted_generate(self: BedrockProvider, system: str, user: str) -> GenerationResult:
        result: GenerationResult = ledger.call(
            "generation", self.model_id, lambda: generate(self, system, user)
        )
        return result

    def counted_embed(self: TitanTextEmbeddingsV2Provider, text_input: str) -> EmbeddingResult:
        result: EmbeddingResult = ledger.call(
            "embedding", self.model_id, lambda: embed(self, text_input)
        )
        return result

    setattr(BedrockProvider, "generate", counted_generate)
    setattr(TitanTextEmbeddingsV2Provider, "embed", counted_embed)


@contextmanager
def pilot_environment(
    ledger: RequestLedger,
    settings: Settings,
    provider: BedrockProvider,
) -> Iterator[None]:
    """Temporarily replace shared pilot state and restore it on every exit."""
    original_settings = api.settings
    original_provider = api.provider
    original_generate = BedrockProvider.generate
    original_embed = TitanTextEmbeddingsV2Provider.embed
    try:
        api.settings = settings
        api.provider = provider
        install_ledger(ledger, generate=original_generate, embed=original_embed)
        yield
    finally:
        setattr(BedrockProvider, "generate", original_generate)
        setattr(TitanTextEmbeddingsV2Provider, "embed", original_embed)
        api.provider = original_provider
        api.settings = original_settings


def planned_embedding_requests(settings: Settings) -> int:
    config = ChunkingConfig(
        target_size=settings.chunk_target_size,
        overlap=settings.chunk_overlap,
        max_size=settings.chunk_max_size,
        min_size=settings.chunk_min_size,
        max_characters=settings.chunk_max_characters,
        chunker_version=settings.chunker_version,
    )
    total = 0
    for name, data, kind in (
        ("resume.txt", RESUME, DocumentType.RESUME),
        ("job.txt", JOB, DocumentType.JOB),
    ):
        extracted = extract_document(
            name,
            data,
            max_pdf_pages=settings.max_pdf_pages,
            max_docx_expanded_size_bytes=settings.max_docx_expanded_size_bytes,
            max_docx_entry_size_bytes=settings.max_docx_entry_size_bytes,
            max_docx_archive_entries=settings.max_docx_archive_entries,
            max_extracted_text_chars=settings.max_extracted_text_chars,
        )
        total += len(chunk_text(extracted, "preflight", kind, owner_id="preflight", filename=name, config=config))
    return total


def estimate_cost(ledger: RequestLedger) -> tuple[float, bool]:
    cost = 0.0
    complete = True
    for entry in ledger.entries:
        if entry["outcome"] != "success":
            complete = False
            continue
        tokens_in = entry["input_tokens"]
        if not isinstance(tokens_in, int):
            complete = False
            continue
        if entry["kind"] == "generation":
            cost += tokens_in * NOVA_LITE_PRICE[0] / 1e6
            tokens_out = entry["output_tokens"]
            if not isinstance(tokens_out, int):
                complete = False
            else:
                cost += tokens_out * NOVA_LITE_PRICE[1] / 1e6
        else:
            cost += tokens_in * TITAN_V2_PRICE_PER_MILLION / 1e6
    return cost, complete


def build_settings() -> Settings:
    configured = Settings(
        _env_file=None  # type: ignore[call-arg]
    ).postgres_integration_test_database_url
    if configured is None:
        raise SystemExit("POSTGRES_INTEGRATION_TEST_DATABASE_URL is required.")
    url = verify_integration_database(configured)
    if (url.port, url.database) != PILOT_DATABASE:
        raise SystemExit("The pilot may only use 127.0.0.1:5435/skillbridge_rag_test.")
    return Settings.model_validate(
        {
            "_env_file": None,
            "llm_provider": "bedrock",
            "aws_region": PILOT_REGION,
            "bedrock_model_id": PILOT_MODEL_ID,
            "embedding_model_id": PILOT_EMBEDDING_MODEL_ID,
            "embedding_dimensions": 1024,
            "embedding_live_execution_enabled": True,
            "document_store": "postgres",
            "database_url": configured,
            "retrieval_mode": "hybrid",
        }
    )


def run(ledger: RequestLedger, settings: Settings) -> dict[str, Any]:
    owner = f"rag-pilot-{uuid4()}"
    headers = {"X-Development-User": owner}
    provider = BedrockProvider(settings)
    results: dict[str, Any] = {"questions": {}}
    with pilot_environment(ledger, settings, provider):
        engine = create_database_engine(settings.database_url)
        try:
            application = api.create_app()

            async def loopback(scope: Any, receive: Any, send: Any) -> None:
                if scope["type"] == "http":
                    scope = {**scope, "client": ("127.0.0.1", 50000)}
                await application(scope, receive, send)

            with TestClient(loopback) as client:
                ledger.purpose = "upload_and_embed"
                resume = client.post("/api/documents/resume", headers=headers, files={"file": ("resume.txt", RESUME)}).json()
                job = client.post("/api/documents/jobs", headers=headers, files={"file": ("job.txt", JOB)}).json()
                ledger.purpose = "structured_analysis"
                analysis = client.post(f"/api/analysis/{job['id']}", headers=headers, params={"resume_id": resume["id"]})
                results["analysis_status"] = analysis.status_code
                if analysis.status_code == 200 and not ledger.exhausted:
                    for name, question in QUESTIONS:
                        if len(ledger.entries) + 2 > ledger.limit:
                            results["questions"][name] = {"skipped": "request ceiling"}
                            break
                        ledger.purpose = name
                        chat = client.post(
                            "/api/chat",
                            headers=headers,
                            json={"question": question, "resume_id": resume["id"], "job_id": job["id"], "analysis": analysis.json()},
                        )
                        body = chat.json() if chat.status_code == 200 else {}
                        results["questions"][name] = {
                            "status": chat.status_code,
                            "answer": body.get("answer"),
                            "evidence_chunk_ids": [item["chunk_id"] for item in body.get("evidence", [])],
                            "evidence": [
                                {"document_id": item["document_id"], "chunk_id": item["chunk_id"]}
                                for item in body.get("evidence", [])
                            ],
                            "cited_chunk_ids": body.get("cited_chunk_ids", []),
                            "evidence_text": [item["quote"] for item in body.get("evidence", [])],
                            "retrieval": body.get("retrieval"),
                        }
            with engine.connect() as connection:
                results["stored_embeddings"] = connection.execute(
                    text(
                        "SELECT count(*) FROM embeddings e JOIN document_versions dv ON dv.id = e.document_version_id "
                        "JOIN documents d ON d.id = dv.document_id WHERE d.owner_id = :owner"
                    ),
                    {"owner": owner},
                ).scalar_one()
        finally:
            try:
                with engine.begin() as connection:
                    connection.execute(text("DELETE FROM documents WHERE owner_id = :owner"), {"owner": owner})
            finally:
                engine.dispose()
    return results


def summarize(ledger: RequestLedger, results: dict[str, Any]) -> dict[str, Any]:
    questions = results.get("questions", {})
    first = questions.get("grounded_relevant", {})
    semantic = questions.get("semantic_paraphrase", {})
    repeat = questions.get("repeat_stability", {})
    insufficient = questions.get("insufficient_evidence", {})
    attribution = questions.get("source_attribution", {})
    successes = [entry for entry in ledger.entries if entry["outcome"] == "success"]
    estimated_cost, cost_complete = estimate_cost(ledger)
    input_tokens = [e["input_tokens"] for e in ledger.entries if isinstance(e["input_tokens"], int)]
    output_tokens = [e["output_tokens"] for e in ledger.entries if isinstance(e["output_tokens"], int)]

    def has_valid_citations(result: dict[str, Any]) -> bool:
        evidence_ids = set(result.get("evidence_chunk_ids", []))
        cited_ids = result.get("cited_chunk_ids", [])
        return bool(cited_ids) and set(cited_ids) <= evidence_ids

    return {
        "model_id": PILOT_MODEL_ID,
        "embedding_model_id": PILOT_EMBEDDING_MODEL_ID,
        "region": PILOT_REGION,
        "requests": len(ledger.entries),
        "request_ceiling": ledger.limit,
        "successes": len(successes),
        "failures": len(ledger.entries) - len(successes),
        "known_input_tokens": sum(input_tokens),
        "known_output_tokens": sum(output_tokens),
        "token_usage_complete": cost_complete,
        "known_usage_cost_estimate_usd": round(estimated_cost, 6),
        "analysis_status": results.get("analysis_status"),
        "stored_embeddings": results.get("stored_embeddings"),
        "checks": {
            "structured_analysis_valid": results.get("analysis_status") == 200,
            "relevant_evidence_retrieved": bool(
                first.get("status") == 200
                and any("Amazon Web Services" in text_ for text_ in first.get("evidence_text", []))
                and (first.get("retrieval") or {}).get("vector_candidates", 0) > 0
            ),
            "grounded_answer_returned": bool(first.get("answer")),
            "source_attribution_resume_fastapi_chunk": bool(
                attribution.get("status") == 200
                and any("FastAPI" in text_ for text_ in attribution.get("evidence_text", []))
                and has_valid_citations(attribution)
            ),
            "semantic_paraphrase_evidence_retrieved": bool(
                semantic.get("status") == 200
                and semantic.get("evidence_chunk_ids")
                and (semantic.get("retrieval") or {}).get("relevance_status") == "relevant"
            ),
            "insufficient_answer_states_not_evidenced": is_abstention(insufficient),
            # Identical retrieval is meaningful even when both runs correctly
            # abstain; generation wording is compared separately below.
            "repeat_retrieval_identical": bool(
                semantic.get("status") == 200
                and repeat.get("status") == 200
                and semantic.get("retrieval") is not None
                and retrieval_signature(semantic) == retrieval_signature(repeat)
            ),
            # Generation variability is reported separately from retrieval stability.
            "repeat_generation_identical": bool(
                semantic.get("answer") == repeat.get("answer")
                and semantic.get("cited_chunk_ids") == repeat.get("cited_chunk_ids")
            ),
            "relevant_answer_citations_valid": bool(
                first.get("status") == 200 and has_valid_citations(first)
            ),
        },
        "questions": questions,
        "ledger": ledger.entries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-live", action="store_true")
    parser.add_argument("--ledger", type=Path, help="Write the full report JSON here.")
    arguments = parser.parse_args()

    settings = build_settings()
    embeddings = planned_embedding_requests(settings)
    planned = embeddings + 1 + 2 * PLANNED_CHAT_QUESTIONS
    print(json.dumps({"planned_requests": planned, "ceiling": REQUEST_CEILING, "embedding_chunks": embeddings}))
    if planned > REQUEST_CEILING - 2:
        raise SystemExit("The plan leaves too little headroom under the request ceiling.")
    if not arguments.execute_live:
        raise SystemExit("Dry run only; pass --execute-live to call Bedrock.")
    try:
        boto3.client("sts", region_name=PILOT_REGION).get_caller_identity()
    except Exception as exc:
        raise SystemExit(f"AWS credentials are unavailable ({type(exc).__name__}); no Bedrock request was made.")

    ledger = RequestLedger(REQUEST_CEILING)
    results = run(ledger, settings)
    report = summarize(ledger, results)
    if arguments.ledger:
        arguments.ledger.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in {"questions", "ledger"}}, indent=2))


if __name__ == "__main__":
    main()
