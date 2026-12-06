from collections.abc import Sequence
from unittest.mock import Mock

import pytest

from app.config import Settings
from app.embedding_service import (
    EMBEDDING_PREPROCESSING_VERSION,
    EmbeddingExecutionDisabledError,
    EmbeddingInputError,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
    build_embedding_orchestrator,
)
from app.embeddings import EmbeddingProviderError, EmbeddingResult
from app.ingestion import ChunkingConfig
from app.models import Chunk, DocumentType


class FakeEmbeddingProvider:
    def __init__(self, results: Sequence[EmbeddingResult | Exception]) -> None:
        self.results = list(results)
        self.inputs: list[str] = []

    def embed(self, text: str) -> EmbeddingResult:
        self.inputs.append(text)
        result = self.results[len(self.inputs) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    def embed_many(self, texts: Sequence[str]) -> tuple[EmbeddingResult, ...]:
        raise AssertionError("The orchestrator should track each request individually.")


def make_chunk(
    index: int,
    *,
    text: str | None = None,
    document_id: str = "doc-1",
    chunker_version: str = "structure-recursive-v1",
) -> Chunk:
    return Chunk(
        id=f"{document_id}-{index}",
        document_id=document_id,
        owner_id="owner-1",
        document_type=DocumentType.RESUME,
        text=text or f"synthetic chunk {index}",
        chunk_sequence=index,
        chunker_version=chunker_version,
    )


def make_result(
    value: float = 0.25,
    *,
    dimensions: int = 4,
    model_id: str = "test-embedding-model",
    input_tokens: int = 3,
    embedding: tuple[float, ...] | None = None,
) -> EmbeddingResult:
    return EmbeddingResult(
        embedding=embedding if embedding is not None else (value,) * dimensions,
        input_tokens=input_tokens,
        model_id=model_id,
        dimensions=dimensions,
        latency_ms=2,
    )


def make_service(
    provider: FakeEmbeddingProvider,
    *,
    max_chunks: int = 20,
) -> EmbeddingOrchestrationService:
    return EmbeddingOrchestrationService(
        provider,
        model_id="test-embedding-model",
        dimensions=4,
        max_chunks_per_operation=max_chunks,
        chunking_config=ChunkingConfig(),
    )


def test_embed_multiple_chunks_preserves_order_identity_and_metadata(
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    service = make_service(provider)
    chunks = [make_chunk(1), make_chunk(2)]

    with caplog.at_level("INFO", logger="app.embedding_service"):
        result = service.embed_chunks(chunks, document_version=7)

    assert provider.inputs == [chunk.text for chunk in chunks]
    assert [item.chunk_id for item in result.embeddings] == [
        chunk.id for chunk in chunks
    ]
    assert [item.chunk_index for item in result.embeddings] == [0, 1]
    assert [item.embedding for item in result.embeddings] == [
        (0.1,) * 4,
        (0.2,) * 4,
    ]
    assert all(item.document_id == "doc-1" for item in result.embeddings)
    assert all(item.document_version == 7 for item in result.embeddings)
    assert all(item.model_id == result.model_id for item in result.embeddings)
    assert all(item.dimensions == 4 for item in result.embeddings)
    assert all(
        item.chunking_config == service.chunking_config for item in result.embeddings
    )
    assert all(
        item.preprocessing_version == EMBEDDING_PREPROCESSING_VERSION
        for item in result.embeddings
    )
    assert all(item.input_tokens == 3 for item in result.embeddings)
    assert all(item.generated_at.tzinfo is not None for item in result.embeddings)
    assert result.input_tokens == 6
    assert result.requests_made == 2
    assert result.processing_status == "succeeded"
    records = [record.__dict__ for record in caplog.records]
    assert "synthetic chunk 1" not in repr(records)
    assert repr(result.embeddings[0].embedding) not in repr(records)


def test_empty_chunks_fail_without_provider_calls() -> None:
    provider = FakeEmbeddingProvider([])

    with pytest.raises(EmbeddingInputError, match="At least one chunk"):
        make_service(provider).embed_chunks([], document_version=0)

    assert provider.inputs == []


@pytest.mark.parametrize(
    "chunks",
    [
        [make_chunk(1, text="  ")],
        [make_chunk(1), make_chunk(1)],
        [make_chunk(1), make_chunk(2, document_id="another-doc")],
        [make_chunk(1, chunker_version="unknown-chunker")],
        [object()],
    ],
)
def test_invalid_batch_is_rejected_before_provider_calls(chunks: list[object]) -> None:
    provider = FakeEmbeddingProvider([])

    with pytest.raises(EmbeddingInputError):
        make_service(provider).embed_chunks(chunks, document_version=0)  # type: ignore[arg-type]

    assert provider.inputs == []


def test_batch_limit_is_enforced_before_provider_calls() -> None:
    provider = FakeEmbeddingProvider([])

    with pytest.raises(EmbeddingInputError, match="configured per-operation limit"):
        make_service(provider, max_chunks=1).embed_chunks(
            [make_chunk(1), make_chunk(2)],
            document_version=0,
        )

    assert provider.inputs == []


def test_invalid_document_version_is_rejected_before_provider_calls() -> None:
    provider = FakeEmbeddingProvider([])

    with pytest.raises(EmbeddingInputError, match="Document version"):
        make_service(provider).embed_chunks([make_chunk(1)], document_version=-1)

    assert provider.inputs == []


@pytest.mark.parametrize(
    "result",
    [
        make_result(dimensions=3),
        make_result(model_id="incompatible-model"),
        make_result(embedding=(0.1, 0.2, float("nan"), 0.4)),
        make_result(embedding=(0.1, 0.2, float("inf"), 0.4)),
        make_result(embedding=(0.1, 0.2, True, 0.4)),  # type: ignore[arg-type]
    ],
)
def test_invalid_provider_vectors_or_metadata_fail_without_success_result(
    result: EmbeddingResult,
) -> None:
    provider = FakeEmbeddingProvider([result])

    with pytest.raises(EmbeddingOperationError) as exc:
        make_service(provider).embed_chunks([make_chunk(1)], document_version=0)

    assert exc.value.processing_status == "failed"
    assert exc.value.requests_made == 1
    assert exc.value.input_tokens == 0
    assert exc.value.operation_id
    assert provider.inputs == ["synthetic chunk 1"]


def test_provider_failure_stops_partial_batch_and_reports_safe_metrics() -> None:
    provider = FakeEmbeddingProvider(
        [
            make_result(input_tokens=5),
            EmbeddingProviderError(
                "Bedrock access denied; check IAM permissions and model access."
            ),
            make_result(),
        ]
    )

    with pytest.raises(EmbeddingOperationError, match="access denied") as exc:
        make_service(provider).embed_chunks(
            [make_chunk(1), make_chunk(2), make_chunk(3)],
            document_version=0,
        )

    assert provider.inputs == ["synthetic chunk 1", "synthetic chunk 2"]
    assert exc.value.processing_status == "failed"
    assert exc.value.requests_made == 2
    assert exc.value.input_tokens == 5
    assert "synthetic chunk" not in str(exc.value)


def test_provider_failure_does_not_fall_back_to_another_provider() -> None:
    failing_provider = FakeEmbeddingProvider(
        [EmbeddingProviderError("Bedrock embedding request timed out.")]
    )
    fallback_provider = FakeEmbeddingProvider([make_result()])

    with pytest.raises(EmbeddingOperationError, match="timed out"):
        make_service(failing_provider).embed_chunks([make_chunk(1)], document_version=0)

    assert failing_provider.inputs == ["synthetic chunk 1"]
    assert fallback_provider.inputs == []


def test_query_embedding_returns_validated_vector_with_one_request() -> None:
    provider = FakeEmbeddingProvider([make_result(0.5)])

    vector = make_service(provider).embed_query("cloud experience")

    assert vector == (0.5,) * 4
    assert provider.inputs == ["cloud experience"]


@pytest.mark.parametrize(
    "result",
    [
        make_result(dimensions=3),
        make_result(model_id="another-model"),
        make_result(embedding=(0.1, float("nan"), 0.3, 0.4)),
        EmbeddingProviderError("Bedrock embedding request was throttled; try again later."),
    ],
)
def test_query_embedding_failures_are_reported_without_the_query(
    result: EmbeddingResult | Exception,
) -> None:
    provider = FakeEmbeddingProvider([result])

    with pytest.raises(EmbeddingOperationError) as exc:
        make_service(provider).embed_query("confidential question")

    assert exc.value.requests_made == 1
    assert "confidential question" not in str(exc.value)


def test_blank_query_is_rejected_before_provider_call() -> None:
    provider = FakeEmbeddingProvider([])

    with pytest.raises(EmbeddingInputError):
        make_service(provider).embed_query("  ")

    assert provider.inputs == []


def test_live_embedding_requires_explicit_opt_in_without_creating_aws_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_client = Mock()
    monkeypatch.setattr("app.embeddings.boto3.client", create_client)
    settings = Settings(_env_file=None)

    with pytest.raises(
        EmbeddingExecutionDisabledError, match="Live embeddings are disabled"
    ):
        build_embedding_orchestrator(settings)

    create_client.assert_not_called()


def test_enabled_builder_uses_configured_finite_batch_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Mock()
    monkeypatch.setattr(
        "app.embedding_service.TitanTextEmbeddingsV2Provider",
        Mock(return_value=provider),
    )
    settings = Settings(
        _env_file=None,
        embedding_live_execution_enabled=True,
        embedding_max_chunks_per_operation=3,
    )

    service = build_embedding_orchestrator(settings)

    assert service.provider is provider
    assert service.max_chunks_per_operation == 3
