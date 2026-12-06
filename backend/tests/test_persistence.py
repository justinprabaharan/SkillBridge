from __future__ import annotations

from collections.abc import Generator, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from inspect import unwrap
import logging
from threading import Event
import traceback
from typing import ContextManager, Literal
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy.engine import Engine, URL

from app.config import Settings
import app.database as database
from app.database import (
    configure_migration_database_url,
    create_database_engine,
    verify_integration_database,
)
from app.embedding_service import (
    EmbeddedChunk,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
)
from app.embeddings import EmbeddingProviderError, EmbeddingResult
from app.ingestion import ChunkingConfig
from app.models import Chunk, DocumentType
from app.persistence import (
    ChunkRecord,
    DocumentRecord,
    DocumentVersionRecord,
    EmbeddingOperationInProgressError,
    EmbeddingOperationRecord,
    EmbeddingPersistenceService,
    InMemoryPersistenceRepository,
    content_fingerprint,
)
import conftest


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
        raise AssertionError("Each chunk is processed separately.")


class BlockingEmbeddingProvider(FakeEmbeddingProvider):
    def __init__(self, entered: Event, release: Event) -> None:
        super().__init__([])
        self.entered = entered
        self.release = release

    def embed(self, text: str) -> EmbeddingResult:
        self.inputs.append(text)
        if len(self.inputs) == 1:
            self.entered.set()
            if not self.release.wait(timeout=5):
                raise AssertionError("The first embedding call was not released.")
        return make_result(0.3)


class FailingEmbeddingPersistenceRepository(InMemoryPersistenceRepository):
    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int:
        raise RuntimeError("synthetic embedding persistence failure")


class FailingFinalizationRepository(InMemoryPersistenceRepository):
    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None:
        raise RuntimeError("synthetic finalization failure")


class ToggleFinalizationRepository(InMemoryPersistenceRepository):
    def __init__(self) -> None:
        super().__init__()
        self.fail_finalization = True

    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None:
        if self.fail_finalization:
            raise RuntimeError("synthetic finalization failure")
        super().finish(
            owner_id,
            operation_id,
            status,
            persisted_chunk_count,
            failure=failure,
        )


class UnavailableAfterStartRepository(InMemoryPersistenceRepository):
    def __init__(self) -> None:
        super().__init__()
        self.unavailable = False

    def start(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
        expected_chunk_count: int,
    ) -> EmbeddingOperationRecord:
        operation = super().start(
            owner_id,
            document_version_id,
            model_id,
            preprocessing_version,
            expected_chunk_count,
        )
        self.unavailable = True
        return operation

    def compatible_chunk_ids(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> frozenset[str]:
        if self.unavailable:
            raise RuntimeError("synthetic database unavailable")
        return super().compatible_chunk_ids(
            owner_id,
            document_version_id,
            model_id,
            preprocessing_version,
        )

    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int:
        if self.unavailable:
            raise RuntimeError("synthetic database unavailable")
        return super().persist_embeddings(
            owner_id,
            document_version_id,
            embeddings,
        )

    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None:
        if self.unavailable:
            raise RuntimeError("synthetic database unavailable")
        super().finish(
            owner_id,
            operation_id,
            status,
            persisted_chunk_count,
            failure=failure,
        )


class PostgreSQLRepositoryContractDouble:
    def __init__(self) -> None:
        self._storage = InMemoryPersistenceRepository()

    def indexing_lock(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> ContextManager[bool]:
        return self._storage.indexing_lock(
            owner_id,
            document_version_id,
            model_id,
            preprocessing_version,
        )

    def ensure_document(
        self,
        owner_id: str,
        document_id: str,
        filename: str,
        document_type: DocumentType,
        content_type: str,
    ) -> DocumentRecord:
        return self._storage.ensure_document(
            owner_id, document_id, filename, document_type, content_type
        )

    def ensure_version(
        self,
        owner_id: str,
        document_id: str,
        content_fingerprint: str,
    ) -> tuple[DocumentVersionRecord, bool]:
        return self._storage.ensure_version(owner_id, document_id, content_fingerprint)

    def get_version(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> DocumentVersionRecord:
        return self._storage.get_version(owner_id, document_version_id)

    def get_chunks(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> tuple[ChunkRecord, ...]:
        return self._storage.get_chunks(owner_id, document_version_id)

    def upsert_chunks(
        self,
        owner_id: str,
        document_version_id: str,
        chunks: Sequence[Chunk],
    ) -> tuple[ChunkRecord, ...]:
        return self._storage.upsert_chunks(owner_id, document_version_id, chunks)

    def compatible_chunk_ids(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> frozenset[str]:
        return self._storage.compatible_chunk_ids(
            owner_id, document_version_id, model_id, preprocessing_version
        )

    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int:
        return self._storage.persist_embeddings(
            owner_id, document_version_id, embeddings
        )

    def start(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
        expected_chunk_count: int,
    ) -> EmbeddingOperationRecord:
        return self._storage.start(
            owner_id,
            document_version_id,
            model_id,
            preprocessing_version,
            expected_chunk_count,
        )

    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None:
        self._storage.finish(
            owner_id, operation_id, status, persisted_chunk_count, failure
        )

    def latest_operation(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> EmbeddingOperationRecord | None:
        return self._storage.latest_operation(
            owner_id, document_version_id, model_id, preprocessing_version
        )


def make_chunks(document_id: str = "doc-1") -> list[Chunk]:
    return [
        Chunk(
            id=f"{document_id}-{index}",
            document_id=document_id,
            owner_id="owner-1",
            document_type=DocumentType.RESUME,
            text=f"chunk {index}",
            chunk_sequence=index,
        )
        for index in (1, 2)
    ]


def make_result(value: float = 0.25) -> EmbeddingResult:
    return EmbeddingResult(
        embedding=(value,) * 1024,
        input_tokens=3,
        model_id="test-embedding-model",
        dimensions=1024,
        latency_ms=1,
    )


def make_service(
    provider: FakeEmbeddingProvider,
    repository: InMemoryPersistenceRepository | None = None,
) -> tuple[EmbeddingPersistenceService, InMemoryPersistenceRepository]:
    if repository is None:
        repository = InMemoryPersistenceRepository()
    orchestrator = EmbeddingOrchestrationService(
        provider,
        model_id="test-embedding-model",
        dimensions=1024,
        max_chunks_per_operation=20,
        chunking_config=ChunkingConfig(),
    )
    return EmbeddingPersistenceService(orchestrator, repository), repository


def persist_document(
    repository: InMemoryPersistenceRepository,
    document_id: str = "doc-1",
    content: bytes = b"resume",
) -> tuple[str, list[Chunk]]:
    chunks = make_chunks(document_id)
    repository.ensure_document(
        "owner-1",
        document_id,
        "resume.txt",
        DocumentType.RESUME,
        "text/plain",
    )
    version, _ = repository.ensure_version(
        "owner-1",
        document_id,
        content_fingerprint(content),
    )
    repository.upsert_chunks("owner-1", version.id, chunks)
    return version.id, chunks


def test_duplicate_document_content_reuses_version() -> None:
    repository = InMemoryPersistenceRepository()
    repository.ensure_document(
        "owner-1", "doc-1", "resume.txt", DocumentType.RESUME, "text/plain"
    )
    first, created = repository.ensure_version(
        "owner-1", "doc-1", content_fingerprint(b"same")
    )
    second, created_again = repository.ensure_version(
        "owner-1", "doc-1", content_fingerprint(b"same")
    )

    assert created is True
    assert created_again is False
    assert first.id == second.id
    assert (
        sum(item.document_id == "doc-1" for item in repository.versions.values()) == 1
    )


def test_document_ownership_is_enforced_at_repository() -> None:
    repository = InMemoryPersistenceRepository()
    repository.ensure_document(
        "owner-1", "doc-1", "resume.txt", DocumentType.RESUME, "text/plain"
    )

    with pytest.raises(KeyError, match="Document not found"):
        repository.ensure_version("owner-2", "doc-1", content_fingerprint(b"resume"))


def test_chunk_reads_are_owner_scoped() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, _ = persist_document(repository)

    with pytest.raises(KeyError, match="Document version not found"):
        repository.get_chunks("owner-2", version_id)


def test_chunk_persistence_preserves_metadata_and_order() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, chunks = persist_document(repository)

    records = tuple(
        item
        for item in repository.chunks.values()
        if item.document_version_id == version_id
    )

    assert [item.external_chunk_id for item in records] == [
        chunk.id for chunk in chunks
    ]
    assert [item.chunk_index for item in records] == [0, 1]
    assert all(item.document_id == "doc-1" for item in records)


def test_persistence_service_creates_document_version_and_chunks() -> None:
    service, repository = make_service(FakeEmbeddingProvider([]))
    chunks = make_chunks()

    version, created, persisted_chunks = service.persist_document(
        "owner-1",
        "doc-1",
        "resume.txt",
        DocumentType.RESUME,
        "text/plain",
        b"resume",
        chunks,
    )

    assert created is True
    assert version.version_number == 1
    assert [chunk.external_chunk_id for chunk in persisted_chunks] == [
        chunk.id for chunk in chunks
    ]
    assert len(repository.chunks) == len(chunks)


def test_persistence_service_reuses_version_through_repository_contract() -> None:
    repository = PostgreSQLRepositoryContractDouble()
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    orchestrator = EmbeddingOrchestrationService(
        provider,
        model_id="test-embedding-model",
        dimensions=1024,
        max_chunks_per_operation=20,
        chunking_config=ChunkingConfig(),
    )
    service = EmbeddingPersistenceService(orchestrator, repository)
    chunks = make_chunks()
    arguments = (
        "owner-1",
        "doc-1",
        "resume.txt",
        DocumentType.RESUME,
        "text/plain",
        b"resume",
    )

    version, created, persisted_chunks = service.persist_document(*arguments, chunks)
    reused_version, created_again, reused_chunks = service.persist_document(
        *arguments, chunks
    )
    operation = service.process_embeddings("owner-1", version.id, chunks)

    assert not hasattr(repository, "chunks")
    assert created is True
    assert created_again is False
    assert reused_version.id == version.id
    assert reused_chunks == persisted_chunks
    assert [chunk.external_chunk_id for chunk in reused_chunks] == [
        chunk.id for chunk in chunks
    ]
    assert operation.status == "succeeded"
    assert len(repository._storage.embeddings) == len(chunks)


def test_duplicate_processing_reuses_existing_compatible_embeddings() -> None:
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    pending = service.indexing_status("owner-1", version_id, len(chunks))
    first = service.process_embeddings("owner-1", version_id, chunks)
    second = service.process_embeddings("owner-1", version_id, chunks)
    indexed = service.indexing_status("owner-1", version_id, len(chunks))

    assert pending.status == "pending" and pending.retryable is True
    assert first.status == "succeeded"
    assert second.status == "succeeded"
    assert indexed.status == "indexed" and indexed.retryable is False
    assert provider.inputs == ["chunk 1", "chunk 2"]
    assert len(repository.embeddings) == 2


def test_owner_cannot_persist_embedding_for_other_owner() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, chunks = persist_document(repository)

    with pytest.raises(KeyError, match="Document not found"):
        repository.persist_embeddings(
            "owner-2",
            version_id,
            [
                type(
                    "Embedded",
                    (),
                    {
                        "chunk_id": chunks[0].id,
                        "model_id": "test-embedding-model",
                        "dimensions": 1024,
                        "embedding": (0.1,) * 1024,
                        "preprocessing_version": "raw_chunk_text_v1",
                        "input_tokens": 3,
                    },
                )(),
            ],
        )


def test_embedding_dimension_validation_is_atomic() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, chunks = persist_document(repository)
    valid = type(
        "Embedded",
        (),
        {
            "chunk_id": chunks[0].id,
            "model_id": "test-embedding-model",
            "dimensions": 1024,
            "embedding": (0.1,) * 1024,
            "preprocessing_version": "raw_chunk_text_v1",
            "input_tokens": 3,
        },
    )()
    invalid = type(
        "Embedded",
        (),
        {
            "chunk_id": chunks[1].id,
            "model_id": "test-embedding-model",
            "dimensions": 4,
            "embedding": (0.1,) * 4,
            "preprocessing_version": "raw_chunk_text_v1",
            "input_tokens": 3,
        },
    )()

    with pytest.raises(ValueError, match="dimensions must be 1024"):
        repository.persist_embeddings(
            "owner-1",
            version_id,
            [valid, invalid],
        )

    assert repository.embeddings == {}


def test_provider_failure_records_failed_operation() -> None:
    provider = FakeEmbeddingProvider(
        [
            EmbeddingProviderError("Bedrock embedding request timed out."),
        ]
    )
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    with pytest.raises(EmbeddingOperationError, match="timed out"):
        service.process_embeddings("owner-1", version_id, chunks)

    operation = next(iter(repository.operations.values()))
    assert operation.status == "failed"
    assert operation.persisted_chunk_count == 0
    assert operation.expected_chunk_count == 2
    status = service.indexing_status("owner-1", version_id, len(chunks))
    assert status.status == "failed"
    assert status.indexed_chunks == 0
    assert status.retryable is True


def test_partial_embedding_results_are_persisted_and_reused_on_retry() -> None:
    provider = FakeEmbeddingProvider(
        [
            make_result(0.1),
            EmbeddingProviderError("Bedrock embedding request timed out."),
            make_result(0.2),
        ]
    )
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    with pytest.raises(EmbeddingOperationError, match="timed out"):
        service.process_embeddings("owner-1", version_id, chunks)

    operation = next(iter(repository.operations.values()))
    compatible = repository.compatible_chunk_ids(
        "owner-1",
        version_id,
        "test-embedding-model",
        "raw_chunk_text_v1",
    )
    status = service.indexing_status("owner-1", version_id, len(chunks))

    assert operation.status == "failed"
    assert operation.persisted_chunk_count == 1
    assert compatible == {f"{version_id}:{chunks[0].id}"}
    assert status.status == "partial"
    assert status.indexed_chunks == 1
    assert status.retryable is True

    retried = service.process_embeddings("owner-1", version_id, chunks)

    assert retried.status == "succeeded"
    assert provider.inputs == ["chunk 1", "chunk 2", "chunk 2"]
    assert len(repository.embeddings) == 2


def test_embeddings_for_a_different_model_are_not_reused() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, chunks = persist_document(repository)
    repository.persist_embeddings(
        "owner-1",
        version_id,
        [
            EmbeddedChunk(
                document_id="doc-1",
                document_version=1,
                chunk_id=chunks[0].id,
                chunk_index=0,
                embedding=(0.9,) * 1024,
                model_id="different-embedding-model",
                dimensions=1024,
                chunking_config=ChunkingConfig(),
                preprocessing_version="raw_chunk_text_v1",
                input_tokens=3,
                generated_at=datetime.now(UTC),
            )
        ],
    )
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    service, _ = make_service(provider, repository)

    operation = service.process_embeddings("owner-1", version_id, chunks)

    assert operation.status == "succeeded"
    assert provider.inputs == ["chunk 1", "chunk 2"]


def test_embedding_persistence_failure_finalizes_operation_as_failed() -> None:
    repository = FailingEmbeddingPersistenceRepository()
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    service, _ = make_service(provider, repository)
    version_id, chunks = persist_document(repository)

    with pytest.raises(RuntimeError, match="synthetic embedding persistence failure"):
        service.process_embeddings("owner-1", version_id, chunks)

    operation = next(iter(repository.operations.values()))
    status = service.indexing_status("owner-1", version_id, len(chunks))

    assert operation.status == "failed"
    assert operation.persisted_chunk_count == 0
    assert operation.failure_status == "embedding persistence failed"
    assert status.status == "failed"
    assert status.retryable is True


def test_finalization_failure_preserves_original_provider_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository = FailingFinalizationRepository()
    provider = FakeEmbeddingProvider(
        [EmbeddingProviderError("synthetic provider failure")]
    )
    service, _ = make_service(provider, repository)
    version_id, chunks = persist_document(repository)

    with pytest.raises(EmbeddingOperationError, match="synthetic provider failure"):
        service.process_embeddings("owner-1", version_id, chunks)

    operation = next(iter(repository.operations.values()))
    assert operation.status == "running"
    assert "Embedding operation finalization failed" in caplog.text


def test_database_unavailable_during_finalization_preserves_provider_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository = UnavailableAfterStartRepository()
    provider = FakeEmbeddingProvider(
        [make_result(0.1), EmbeddingProviderError("synthetic provider failure")]
    )
    service, _ = make_service(provider, repository)
    version_id, chunks = persist_document(repository)

    with pytest.raises(EmbeddingOperationError, match="synthetic provider failure"):
        service.process_embeddings("owner-1", version_id, chunks)

    operation = next(iter(repository.operations.values()))
    assert operation.status == "running"
    assert "Partial embedding persistence failed" in caplog.text
    assert "Embedding progress read failed during finalization" in caplog.text
    assert "Embedding operation finalization failed" in caplog.text

    partial = next(
        record
        for record in caplog.records
        if record.message == "Partial embedding persistence failed"
    )
    assert partial.document_version_id == version_id
    assert partial.embedding_count == 1
    progress = next(
        record
        for record in caplog.records
        if record.message == "Embedding progress read failed during finalization"
    )
    assert progress.document_version_id == version_id
    finalization = next(
        record
        for record in caplog.records
        if record.message == "Embedding operation finalization failed"
    )
    assert finalization.document_version_id == version_id
    assert finalization.operation_id == operation.id
    assert finalization.status == "failed"
    assert finalization.persisted_chunk_count == 0
    assert finalization.failure_status == "embedding generation failed"
    assert finalization.model_id == "test-embedding-model"
    assert finalization.preprocessing_version == "raw_chunk_text_v1"


def test_finalization_failure_after_persisted_vectors_recovers_without_reembedding() -> None:
    repository = ToggleFinalizationRepository()
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    service, _ = make_service(provider, repository)
    version_id, chunks = persist_document(repository)

    with pytest.raises(RuntimeError, match="synthetic finalization failure"):
        service.process_embeddings("owner-1", version_id, chunks)

    assert provider.inputs == ["chunk 1", "chunk 2"]
    assert len(repository.embeddings) == 2
    stale = next(iter(repository.operations.values()))
    assert stale.status == "running"
    status = service.indexing_status("owner-1", version_id, len(chunks))
    assert status.status == "indexed"
    assert status.retryable is False

    repository.fail_finalization = False
    recovered = service.process_embeddings("owner-1", version_id, chunks)

    assert recovered.status == "succeeded"
    assert recovered.persisted_chunk_count == 2
    assert provider.inputs == ["chunk 1", "chunk 2"]
    assert len(repository.embeddings) == 2
    operations = list(repository.operations.values())
    assert len(operations) == 2
    interrupted = next(
        operation for operation in operations if operation.status == "failed"
    )
    assert interrupted.failure_status == "embedding operation interrupted"
    assert service.indexing_status("owner-1", version_id, len(chunks)).status == (
        "indexed"
    )


def test_stale_running_recovery_is_scoped_to_model_and_preprocessing() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, _ = persist_document(repository)

    first = repository.start("owner-1", version_id, "model-a", "pre-v1", 2)
    other = repository.start("owner-1", version_id, "model-b", "pre-v1", 2)

    assert repository.operations[first.id].status == "running"
    assert repository.operations[other.id].status == "running"

    replacement = repository.start("owner-1", version_id, "model-a", "pre-v1", 2)

    assert repository.operations[first.id].status == "failed"
    assert (
        repository.operations[first.id].failure_status
        == "embedding operation interrupted"
    )
    assert repository.operations[other.id].status == "running"
    assert repository.operations[replacement.id].status == "running"


def test_successful_operation_is_finalized_with_persisted_chunk_count() -> None:
    provider = FakeEmbeddingProvider([make_result(0.1), make_result(0.2)])
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    operation = service.process_embeddings("owner-1", version_id, chunks)

    stored = repository.latest_operation(
        "owner-1",
        version_id,
        "test-embedding-model",
        "raw_chunk_text_v1",
    )
    assert operation.status == "succeeded"
    assert operation.persisted_chunk_count == 2
    assert stored == operation


def test_retry_after_failed_operation_reuses_lock_and_succeeds() -> None:
    provider = FakeEmbeddingProvider(
        [
            EmbeddingProviderError("synthetic provider failure"),
            make_result(0.1),
            make_result(0.2),
        ]
    )
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    with pytest.raises(EmbeddingOperationError, match="synthetic provider failure"):
        service.process_embeddings("owner-1", version_id, chunks)

    retried = service.process_embeddings("owner-1", version_id, chunks)

    assert retried.status == "succeeded"
    assert provider.inputs == ["chunk 1", "chunk 1", "chunk 2"]
    assert len(repository.embeddings) == 2
    stored = repository.latest_operation(
        "owner-1",
        version_id,
        "test-embedding-model",
        "raw_chunk_text_v1",
    )
    assert stored is not None
    assert stored.status == "succeeded"
    assert stored.persisted_chunk_count == 2


def test_concurrent_indexing_for_the_same_scope_calls_provider_once() -> None:
    entered = Event()
    release = Event()
    provider = BlockingEmbeddingProvider(entered, release)
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            service.process_embeddings, "owner-1", version_id, chunks
        )
        assert entered.wait(timeout=5)
        with pytest.raises(EmbeddingOperationInProgressError):
            service.process_embeddings("owner-1", version_id, chunks)
        assert provider.inputs == ["chunk 1"]
        release.set()
        operation = future.result(timeout=5)

    assert operation.status == "succeeded"
    assert provider.inputs == ["chunk 1", "chunk 2"]
    assert len(repository.embeddings) == 2


def test_concurrent_indexing_of_a_different_version_is_not_blocked() -> None:
    repository = InMemoryPersistenceRepository()
    entered = Event()
    release = Event()
    blocking_provider = BlockingEmbeddingProvider(entered, release)
    first_service, _ = make_service(blocking_provider, repository)
    other_provider = FakeEmbeddingProvider([make_result(0.4), make_result(0.5)])
    other_service, _ = make_service(other_provider, repository)
    first_version_id, chunks = persist_document(repository)
    second_version, created = repository.ensure_version(
        "owner-1",
        "doc-1",
        content_fingerprint(b"different resume"),
    )
    repository.upsert_chunks("owner-1", second_version.id, chunks)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            first_service.process_embeddings,
            "owner-1",
            first_version_id,
            chunks,
        )
        assert entered.wait(timeout=5)
        second_operation = other_service.process_embeddings(
            "owner-1", second_version.id, chunks
        )
        release.set()
        first_operation = future.result(timeout=5)

    assert created is True
    assert second_operation.status == "succeeded"
    assert first_operation.status == "succeeded"
    assert other_provider.inputs == ["chunk 1", "chunk 2"]


def test_indexing_lock_allows_a_different_owner_scope() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, _ = persist_document(repository)

    with repository.indexing_lock(
        "owner-1", version_id, "model-a", "raw_chunk_text_v1"
    ) as first:
        with repository.indexing_lock(
            "owner-2", version_id, "model-a", "raw_chunk_text_v1"
        ) as different_owner:
            assert first is True
            assert different_owner is True


def test_indexing_lock_allows_a_different_model_or_preprocessing_scope() -> None:
    repository = InMemoryPersistenceRepository()
    version_id, _ = persist_document(repository)

    with repository.indexing_lock(
        "owner-1", version_id, "model-a", "raw_chunk_text_v1"
    ) as first:
        with repository.indexing_lock(
            "owner-1", version_id, "model-b", "raw_chunk_text_v1"
        ) as different_model:
            with repository.indexing_lock(
                "owner-1", version_id, "model-a", "different-preprocessing"
            ) as different_preprocessing:
                assert first is True
                assert different_model is True
                assert different_preprocessing is True


def test_failed_indexing_attempt_releases_coordination() -> None:
    provider = FakeEmbeddingProvider(
        [EmbeddingProviderError("synthetic provider failure")]
    )
    service, repository = make_service(provider)
    version_id, chunks = persist_document(repository)

    with pytest.raises(EmbeddingOperationError):
        service.process_embeddings("owner-1", version_id, chunks)

    with repository.indexing_lock(
        "owner-1",
        version_id,
        "test-embedding-model",
        "raw_chunk_text_v1",
    ) as acquired:
        assert acquired is True


def test_1024_dimensions_are_required_for_persistence() -> None:
    provider = FakeEmbeddingProvider([make_result()])
    repository = InMemoryPersistenceRepository()

    with pytest.raises(ValueError, match="1024"):
        EmbeddingPersistenceService(
            EmbeddingOrchestrationService(
                provider,
                model_id="test",
                dimensions=4,
                max_chunks_per_operation=20,
                chunking_config=ChunkingConfig(),
            ),
            repository,
        )


def make_integration_url(
    *,
    drivername: str = "postgresql+psycopg",
    username: str | None = "skillbridge",
    password: str | None = None,
    host: str | None = "127.0.0.1",
    port: int | None = 5434,
    database: str | None = "skillbridge_test",
    query: Mapping[str, Sequence[str] | str] | None = None,
) -> URL:
    url = URL.create(
        drivername=drivername,
        username=username,
        password=password if password is not None else f"synthetic-{uuid4()}",
        host=host,
        port=port,
        database=database,
    )
    if query is not None:
        url = url.set(query=query)
    return url


def _traceback_output(
    error: BaseException,
) -> tuple[str, str, tuple[str, ...]]:
    ordinary = "".join(traceback.format_exception(error))
    captured = traceback.TracebackException.from_exception(error, capture_locals=True)
    captured_output = "".join(captured.format())
    local_representations = tuple(
        representation
        for frame in captured.stack
        for representation in (frame.locals or {}).values()
    )
    return ordinary, captured_output, local_representations


def _capture_validation_traceback(
    database_url: SecretStr,
) -> tuple[str, str, tuple[str, ...]]:
    try:
        verify_integration_database(database_url)
    except ValueError as error:
        return _traceback_output(error)
    raise AssertionError("The invalid integration URL unexpectedly passed validation.")


def _capture_engine_failure_traceback(
    database_url: SecretStr,
) -> tuple[str, str, tuple[str, ...]]:
    try:
        create_database_engine(database_url)
    except RuntimeError as error:
        return _traceback_output(error)
    raise AssertionError("The mocked engine construction unexpectedly succeeded.")


def _assert_traceback_redacts_url(
    output: tuple[str, str, tuple[str, ...]],
    password: str,
    full_url: str,
) -> None:
    ordinary, captured, local_representations = output
    for item in (ordinary, captured, *local_representations):
        assert password not in item
        assert full_url not in item


def test_secret_str_representations_hide_password() -> None:
    password = f"synthetic-{uuid4()}"
    secret = SecretStr(password)

    assert password not in str(secret)
    assert password not in repr(secret)


def test_sqlalchemy_url_representation_hides_password() -> None:
    url = make_integration_url()

    assert url.password is not None
    assert url.password not in repr(url)
    assert url.render_as_string(hide_password=False) not in repr(url)


def test_database_configuration_is_a_secret_str(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = make_integration_url()
    full_url = url.render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", full_url)

    settings = Settings()

    assert isinstance(settings.database_url, SecretStr)
    assert full_url not in repr(settings)


def test_integration_settings_representations_hide_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = f"synthetic-{uuid4()}"
    url = make_integration_url(password=password)
    monkeypatch.setenv(
        "POSTGRES_INTEGRATION_TEST_DATABASE_URL",
        url.render_as_string(hide_password=False),
    )
    settings = Settings()

    assert password not in repr(settings)
    assert password not in str(settings)
    assert settings.postgres_integration_test_database_url is not None
    assert (
        verify_integration_database(settings.postgres_integration_test_database_url)
        == url
    )


def test_settings_validation_error_hides_integration_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = f"synthetic-{uuid4()}"
    url = make_integration_url(password=password)
    monkeypatch.setenv(
        "POSTGRES_INTEGRATION_TEST_DATABASE_URL",
        url.render_as_string(hide_password=False),
    )
    monkeypatch.setenv("CHUNK_OVERLAP", "1000")

    with pytest.raises(ValidationError) as error:
        Settings()

    assert password not in str(error.value)
    assert password not in repr(error.value)
    assert password not in repr(error.value.errors())


def test_settings_structured_type_error_hides_integration_password() -> None:
    password = f"synthetic-{uuid4()}"
    url = make_integration_url(password=password)

    with pytest.raises(ValidationError) as error:
        Settings.model_validate(
            {
                "postgres_integration_test_database_url": [
                    url.render_as_string(hide_password=False)
                ]
            }
        )

    assert password not in repr(error.value.errors())


def test_integration_fixture_url_representation_hides_password(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = make_integration_url(port=5434)
    password = url.password
    assert password is not None
    full_url = url.render_as_string(hide_password=False)
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ENABLED", "true")
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS", "true")
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_DATABASE_URL", full_url)

    fixture: Generator[SecretStr, None, None] = unwrap(
        conftest.postgres_integration_url
    )()
    try:
        secret_url = next(fixture)
        logging.getLogger(__name__).warning(
            "Fixture URL: %s %r", secret_url, secret_url
        )
        for output in (
            str(secret_url),
            repr(secret_url),
            f"{secret_url}",
            f"{secret_url!r}",
            caplog.text,
        ):
            assert password not in output
            assert full_url not in output
    finally:
        fixture.close()


def test_engine_receives_structured_url_without_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_url = make_integration_url()
    full_url = expected_url.render_as_string(hide_password=False)
    received_urls: list[URL] = []
    original_create_engine = database.create_engine

    def capture_engine(url: URL, **kwargs: object) -> Engine:
        received_urls.append(url)
        return original_create_engine(url, **kwargs)

    monkeypatch.setattr(database, "create_engine", capture_engine)
    engine = create_database_engine(SecretStr(full_url))
    try:
        assert received_urls == [expected_url]
        assert engine.url.username == expected_url.username
        assert engine.url.password == expected_url.password
        assert engine.url.host == expected_url.host
        assert engine.url.port == expected_url.port
        assert engine.url.database == expected_url.database
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "url",
    [
        make_integration_url(host="remote.invalid"),
        SecretStr("malformed synthetic-password-url"),
    ],
)
def test_validation_tracebacks_do_not_expose_database_credentials(
    url: URL | SecretStr,
) -> None:
    if isinstance(url, URL):
        password = url.password
        full_url = url.render_as_string(hide_password=False)
        secret_url = SecretStr(full_url)
    else:
        password = "synthetic-password"
        full_url = str(url.get_secret_value())
        secret_url = url

    assert password is not None
    output = _capture_validation_traceback(secret_url)

    _assert_traceback_redacts_url(output, password, full_url)


def test_engine_failure_traceback_does_not_expose_database_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = make_integration_url()
    password = url.password
    full_url = url.render_as_string(hide_password=False)

    def fail_engine(url: URL, **kwargs: object) -> Engine:
        raise RuntimeError("Synthetic engine-construction failure.")

    monkeypatch.setattr(database, "create_engine", fail_engine)
    output = _capture_engine_failure_traceback(SecretStr(full_url))

    assert password is not None
    _assert_traceback_redacts_url(output, password, full_url)


@pytest.mark.parametrize(
    ("enabled", "expected_exception", "message"),
    [
        ("false", pytest.skip.Exception, "were not requested"),
        ("true", pytest.fail.Exception, "require explicit migration opt-in"),
    ],
)
def test_integration_fixture_stops_before_reading_secrets_without_opt_in(
    monkeypatch: pytest.MonkeyPatch,
    enabled: str,
    expected_exception: type[BaseException],
    message: str,
) -> None:
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ENABLED", enabled)
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS", "false")

    fixture: Iterator[SecretStr] = unwrap(conftest.postgres_integration_url)()

    with pytest.raises(expected_exception, match=message):
        next(fixture)


def test_integration_fixture_requires_an_explicit_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ENABLED", "true")
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS", "true")
    monkeypatch.delenv("POSTGRES_INTEGRATION_TEST_DATABASE_URL", raising=False)
    fixture: Generator[SecretStr, None, None] = unwrap(
        conftest.postgres_integration_url
    )()

    with pytest.raises(pytest.fail.Exception, match="require an explicit"):
        next(fixture)


def test_integration_fixture_accepts_explicit_isolated_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = make_integration_url(port=5434)
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ENABLED", "true")
    monkeypatch.setenv("POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS", "true")
    monkeypatch.setenv(
        "POSTGRES_INTEGRATION_TEST_DATABASE_URL",
        url.render_as_string(hide_password=False),
    )

    fixture: Generator[SecretStr, None, None] = unwrap(
        conftest.postgres_integration_url
    )()
    try:
        assert next(fixture) == SecretStr(url.render_as_string(hide_password=False))
    finally:
        fixture.close()


def test_postgres_engine_rejects_wrong_database_before_yield(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResult:
        def scalar_one(self) -> str:
            return "unexpected_database"

    class FakeConnection:
        def __enter__(self) -> "FakeConnection":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, statement: object) -> FakeResult:
            return FakeResult()

    class FakeEngine:
        disposed = False

        def connect(self) -> FakeConnection:
            return FakeConnection()

        def dispose(self) -> None:
            self.disposed = True

    engine = FakeEngine()
    monkeypatch.setattr(conftest, "create_database_engine", lambda _: engine)
    fixture: Generator[Engine, None, None] = unwrap(conftest.postgres_engine)(
        SecretStr("synthetic-test-url")
    )

    with pytest.raises(RuntimeError, match="unexpected database"):
        next(fixture)

    assert engine.disposed is True


def test_integration_database_accepts_isolated_test_port() -> None:
    url = make_integration_url(port=5434)

    assert verify_integration_database(url) == url


def test_integration_database_accepts_dedicated_rag_database() -> None:
    url = make_integration_url(port=5435, database="skillbridge_rag_test")

    assert verify_integration_database(url) == url


def test_integration_database_accepts_only_the_required_loopback_host() -> None:
    url = make_integration_url(host="127.0.0.1")

    assert verify_integration_database(url) == url


@pytest.mark.parametrize(
    "url",
    [
        make_integration_url(drivername="sqlite"),
        make_integration_url(drivername="postgresql+asyncpg"),
        make_integration_url(database="skillbridge"),
        make_integration_url(host="db.example.com"),
        make_integration_url(host="localhost"),
        make_integration_url(port=5432),
        make_integration_url(port=5433),
        make_integration_url(port=5435),
        make_integration_url(port=5434, database="skillbridge_rag_test"),
        make_integration_url(port=5435, database="skillbridge_test"),
        make_integration_url(username=""),
        make_integration_url(password=""),
        make_integration_url(query={"sslmode": "require"}),
    ],
)
def test_integration_database_rejects_unsafe_url_configurations(
    url: URL,
) -> None:
    with pytest.raises(ValueError):
        verify_integration_database(url)


def test_integration_database_rejects_missing_or_malformed_urls() -> None:
    for url in (SecretStr(""), SecretStr("not a URL")):
        with pytest.raises(ValueError):
            verify_integration_database(url)


def test_integration_database_errors_do_not_expose_password() -> None:
    password = f"synthetic-{uuid4()}"
    url = make_integration_url(password=password, host="remote.invalid")

    with pytest.raises(ValueError) as error:
        verify_integration_database(url)

    assert password not in str(error.value)
    assert url.render_as_string(hide_password=False) not in str(error.value)


def test_integration_migrations_require_explicit_migration_opt_in() -> None:
    configuration = {"sqlalchemy.url": "ini-url"}
    application_url = make_integration_url()
    integration_url = make_integration_url()

    with pytest.raises(RuntimeError, match="explicit migration opt-in"):
        configure_migration_database_url(
            configuration,
            database_url=application_url,
            integration_enabled=True,
            integration_database_url=integration_url,
            allow_integration_migrations=False,
        )

    assert configuration["sqlalchemy.url"] == "ini-url"


def test_integration_migrations_do_not_fall_back_to_application_url() -> None:
    configuration = {"sqlalchemy.url": "ini-url"}
    application_url = make_integration_url()

    with pytest.raises(ValueError, match="integration database URL is required"):
        configure_migration_database_url(
            configuration,
            database_url=application_url,
            integration_enabled=True,
            integration_database_url=None,
            allow_integration_migrations=True,
        )

    assert configuration["sqlalchemy.url"] == "ini-url"


def test_integration_migrations_select_only_the_dedicated_url() -> None:
    configuration = {"sqlalchemy.url": "ini-url"}
    application_url = make_integration_url()
    integration_url = make_integration_url()

    configure_migration_database_url(
        configuration,
        database_url=application_url,
        integration_enabled=True,
        integration_database_url=integration_url,
        allow_integration_migrations=True,
    )

    assert configuration["sqlalchemy.url"] == integration_url


def test_normal_migrations_keep_the_application_database_url() -> None:
    configuration = {"sqlalchemy.url": "ini-url"}
    application_url = make_integration_url()

    configure_migration_database_url(
        configuration,
        database_url=application_url,
        integration_enabled=False,
        integration_database_url=None,
        allow_integration_migrations=False,
    )

    assert configuration["sqlalchemy.url"] == application_url
