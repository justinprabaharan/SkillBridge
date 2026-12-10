from types import SimpleNamespace
from typing import Any

import pytest

import app.main as api
from app.embeddings import EmbeddingResult, TitanTextEmbeddingsV2Provider
from app.providers import BedrockProvider, GenerationResult
from scripts.run_rag_pilot import (
    QUESTIONS,
    RequestLedger,
    estimate_cost,
    is_abstention,
    pilot_environment,
    retrieval_signature,
    summarize,
)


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


def install_fake_provider_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, Any, list[str], list[tuple[str, str]]]:
    generation_calls: list[tuple[str, str]] = []
    embedding_calls: list[str] = []

    def fake_generate(
        self: BedrockProvider, system_prompt: str, user_prompt: str
    ) -> GenerationResult:
        generation_calls.append((system_prompt, user_prompt))
        return GenerationResult(
            "answer", input_tokens=1, output_tokens=1, latency_ms=1
        )

    def fake_embed(
        self: TitanTextEmbeddingsV2Provider, text: str
    ) -> EmbeddingResult:
        embedding_calls.append(text)
        return EmbeddingResult(
            embedding=(0.0,) * 1024,
            input_tokens=1,
            model_id="fake-embedding-model",
            dimensions=1024,
            latency_ms=1,
        )

    monkeypatch.setattr(BedrockProvider, "generate", fake_generate)
    monkeypatch.setattr(TitanTextEmbeddingsV2Provider, "embed", fake_embed)
    return fake_generate, fake_embed, embedding_calls, generation_calls


def call_fake_providers() -> None:
    BedrockProvider.generate(SimpleNamespace(model_id="generation-model"), "system", "user")
    TitanTextEmbeddingsV2Provider.embed(
        SimpleNamespace(model_id="embedding-model"), "chunk text"
    )


def test_pilot_environment_restores_state_after_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_settings = api.settings
    original_provider = api.provider
    fake_generate, fake_embed, embedding_calls, generation_calls = (
        install_fake_provider_methods(monkeypatch)
    )
    ledger = RequestLedger(5)
    pilot_settings = object()
    pilot_provider = object()

    with pilot_environment(ledger, pilot_settings, pilot_provider):  # type: ignore[arg-type]
        assert api.settings is pilot_settings
        assert api.provider is pilot_provider
        call_fake_providers()
        assert len(ledger.entries) == 2

    assert api.settings is original_settings
    assert api.provider is original_provider
    assert BedrockProvider.generate is fake_generate
    assert TitanTextEmbeddingsV2Provider.embed is fake_embed
    assert embedding_calls == ["chunk text"]
    assert generation_calls == [("system", "user")]


def test_pilot_environment_restores_state_after_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_settings = api.settings
    original_provider = api.provider
    fake_generate, fake_embed, _, _ = install_fake_provider_methods(monkeypatch)

    with pytest.raises(RuntimeError, match="synthetic pilot failure"):
        with pilot_environment(
            RequestLedger(5),
            object(),  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
        ):
            raise RuntimeError("synthetic pilot failure")

    assert api.settings is original_settings
    assert api.provider is original_provider
    assert BedrockProvider.generate is fake_generate
    assert TitanTextEmbeddingsV2Provider.embed is fake_embed


def test_pilot_environment_restores_state_after_setup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_settings = api.settings
    original_provider = api.provider
    fake_generate, fake_embed, _, _ = install_fake_provider_methods(monkeypatch)

    def partial_generate(
        self: BedrockProvider, system_prompt: str, user_prompt: str
    ) -> GenerationResult:
        return GenerationResult(
            "partial", input_tokens=1, output_tokens=1, latency_ms=1
        )

    def broken_install(
        ledger: RequestLedger,
        *,
        generate: Any,
        embed: Any,
    ) -> None:
        setattr(BedrockProvider, "generate", partial_generate)
        raise RuntimeError("synthetic setup failure")

    monkeypatch.setattr("scripts.run_rag_pilot.install_ledger", broken_install)

    with pytest.raises(RuntimeError, match="synthetic setup failure"):
        with pilot_environment(
            RequestLedger(5),
            object(),  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
        ):
            pass

    assert api.settings is original_settings
    assert api.provider is original_provider
    assert BedrockProvider.generate is fake_generate
    assert TitanTextEmbeddingsV2Provider.embed is fake_embed


def test_consecutive_pilot_runs_do_not_stack_ledger_wrappers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_generate, _, _, _ = install_fake_provider_methods(monkeypatch)
    first_ledger = RequestLedger(5)
    second_ledger = RequestLedger(5)

    with pilot_environment(first_ledger, object(), object()):  # type: ignore[arg-type]
        BedrockProvider.generate(SimpleNamespace(model_id="model"), "system", "user")
    with pilot_environment(second_ledger, object(), object()):  # type: ignore[arg-type]
        BedrockProvider.generate(SimpleNamespace(model_id="model"), "system", "user")

    assert len(first_ledger.entries) == 1
    assert len(second_ledger.entries) == 1
    assert BedrockProvider.generate is fake_generate


def test_provider_calls_after_pilot_are_not_recorded_in_pilot_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_provider_methods(monkeypatch)
    ledger = RequestLedger(5)

    with pilot_environment(ledger, object(), object()):  # type: ignore[arg-type]
        BedrockProvider.generate(SimpleNamespace(model_id="model"), "system", "user")
    assert len(ledger.entries) == 1

    BedrockProvider.generate(SimpleNamespace(model_id="model"), "system", "user")

    assert len(ledger.entries) == 1


def test_pilot_abstention_prefers_structured_retrieval_state() -> None:
    assert is_abstention(
        {
            "status": 200,
            "answer": "A confident answer.",
            "retrieval": {"insufficient_evidence": True},
            "cited_chunk_ids": ["chunk"],
        }
    )
    assert is_abstention(
        {
            "status": 200,
            "answer": "A confident answer.",
            "retrieval": {"relevance_status": "uncertain"},
            "cited_chunk_ids": ["chunk"],
        }
    )
    assert not is_abstention(
        {
            "status": 200,
            "answer": "A grounded answer.",
            "retrieval": {"relevance_status": "relevant", "insufficient_evidence": False},
            "cited_chunk_ids": ["chunk"],
        }
    )


def test_pilot_abstention_recognizes_validated_abstention_wording() -> None:
    for answer in (
        "Retrieved passages could not be verified as relevant, so I cannot answer reliably.",
        "One passage cannot answer reliably for this question.",
    ):
        assert is_abstention({"status": 200, "answer": answer}) is True


def test_pilot_repeat_stability_uses_the_same_question_twice() -> None:
    questions = dict(QUESTIONS)

    assert questions["repeat_stability"] == questions["semantic_paraphrase"]


def test_pilot_repeat_retrieval_compares_identities_not_generation_wording() -> None:
    semantic = {
        "status": 200,
        "answer": "First wording.",
        "evidence_chunk_ids": ["resume-chunk"],
        "cited_chunk_ids": ["resume-chunk"],
        "evidence": [{"document_id": "resume", "chunk_id": "resume-chunk"}],
        "retrieval": {
            "lexical_candidates": 0,
            "vector_candidates": 1,
            "unembedded_chunks": 0,
            "relevance_status": "relevant",
            "insufficient_evidence": False,
        },
    }
    repeat = {
        **semantic,
        "answer": "Second wording.",
        "cited_chunk_ids": ["resume-chunk"],
    }
    report = summarize(
        RequestLedger(1), {"questions": {"semantic_paraphrase": semantic, "repeat_stability": repeat}}
    )

    assert retrieval_signature(semantic) == retrieval_signature(repeat)
    assert report["checks"]["repeat_retrieval_identical"] is True
    assert report["checks"]["repeat_generation_identical"] is False


def test_pilot_repeat_retrieval_is_stable_when_both_runs_abstain() -> None:
    empty = {
        "status": 200,
        "answer": "No sufficiently relevant evidence was found.",
        "evidence_chunk_ids": [],
        "cited_chunk_ids": [],
        "evidence": [],
        "retrieval": {
            "lexical_candidates": 0,
            "vector_candidates": 0,
            "unembedded_chunks": 0,
            "relevance_status": "none",
            "insufficient_evidence": True,
        },
    }
    report = summarize(
        RequestLedger(1),
        {"questions": {"semantic_paraphrase": empty, "repeat_stability": dict(empty)}},
    )

    assert report["checks"]["repeat_retrieval_identical"] is True


def test_pilot_repeat_retrieval_detects_ranking_change() -> None:
    base = {
        "status": 200,
        "evidence_chunk_ids": ["a", "b"],
        "cited_chunk_ids": [],
        "evidence": [
            {"document_id": "resume", "chunk_id": "a"},
            {"document_id": "resume", "chunk_id": "b"},
        ],
        "retrieval": {
            "lexical_candidates": 0,
            "vector_candidates": 2,
            "unembedded_chunks": 0,
            "relevance_status": "relevant",
            "insufficient_evidence": False,
        },
    }
    changed = {
        **base,
        "evidence_chunk_ids": ["b", "a"],
        "evidence": list(reversed(base["evidence"])),
    }
    report = summarize(
        RequestLedger(1),
        {"questions": {"semantic_paraphrase": base, "repeat_stability": changed}},
    )

    assert report["checks"]["repeat_retrieval_identical"] is False
