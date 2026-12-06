from types import SimpleNamespace

import pytest

from app.providers import GenerationResult
from scripts.run_rag_pilot import RequestLedger, estimate_cost, summarize


def test_pilot_cost_uses_observed_usage_and_marks_missing_usage() -> None:
    ledger = RequestLedger(3)
    ledger.call(
        "generation",
        "generation-model",
        lambda: GenerationResult(
            "answer", input_tokens=100, output_tokens=20, latency_ms=1
        ),
    )
    ledger.call(
        "embedding",
        "embedding-model",
        lambda: SimpleNamespace(input_tokens=50, latency_ms=1),
    )
    cost, complete = estimate_cost(ledger)

    assert cost == pytest.approx((100 * 0.063 + 20 * 0.252 + 50 * 0.02) / 1e6)
    assert complete is True


def test_pilot_cost_does_not_treat_failed_request_usage_as_zero() -> None:
    ledger = RequestLedger(1)

    def failed_call() -> None:
        raise RuntimeError("synthetic failure")

    with pytest.raises(RuntimeError, match="synthetic failure"):
        ledger.call("generation", "generation-model", failed_call)

    cost, complete = estimate_cost(ledger)

    assert cost == 0
    assert complete is False


def test_pilot_requires_chat_citations_to_match_retrieved_chunks() -> None:
    ledger = RequestLedger(1)
    results = {
        "analysis_status": 200,
        "stored_embeddings": 2,
        "questions": {
            "grounded_relevant": {
                "status": 200,
                "answer": "The resume names AWS.",
                "evidence_chunk_ids": ["resume-chunk"],
                "cited_chunk_ids": ["resume-chunk"],
                "evidence_text": ["Amazon Web Services"],
                "retrieval": {"vector_candidates": 1},
            },
            "source_attribution": {
                "status": 200,
                "evidence_chunk_ids": ["resume-chunk"],
                "cited_chunk_ids": ["resume-chunk"],
                "evidence_text": ["FastAPI"],
            },
            "insufficient_evidence": {
                "answer": "The retrieved evidence does not support a reliable answer."
            },
            "repeat_stability": {"evidence_chunk_ids": ["resume-chunk"]},
        },
    }

    report = summarize(ledger, results)
    assert report["checks"]["relevant_answer_citations_valid"] is True
    assert report["checks"]["source_attribution_resume_fastapi_chunk"] is True

    results["questions"]["source_attribution"]["cited_chunk_ids"] = ["forged-chunk"]
    report = summarize(ledger, results)
    assert report["checks"]["source_attribution_resume_fastapi_chunk"] is False
