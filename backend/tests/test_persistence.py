from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import pytest

from app.config import Settings
from app.database import verify_integration_database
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
    EmbeddingOperationRecord,
    EmbeddingPersistenceService,
    InMemoryPersistenceRepository,
    content_fingerprint,
)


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


class PostgreSQLRepositoryContractDouble:
    def __init__(self) -> None:
        self._storage = InMemoryPersistenceRepository()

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
) -> tuple[EmbeddingPersistenceService, InMemoryPersistenceRepository]:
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

    first = service.process_embeddings("owner-1", version_id, chunks)
    second = service.process_embeddings("owner-1", version_id, chunks)

    assert first.status == "succeeded"
    assert second.status == "succeeded"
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


def test_integration_database_requires_explicit_test_target() -> None:
    with pytest.raises(ValueError, match="without 'test'"):
        verify_integration_database(
            "postgresql+psycopg://user:pass@localhost/skillbridge"
        )


@pytest.mark.skipif(
    not Settings(_env_file=None).postgres_integration_test_database_url
    or not Settings(_env_file=None).postgres_integration_test_allow_migrations,
    reason="PostgreSQL integration test is opt-in",
)
def test_postgresql_integration_is_explicitly_configured() -> None:
    settings = Settings(_env_file=None)
    url = verify_integration_database(
        settings.postgres_integration_test_database_url or ""
    )
    assert "test" in url
