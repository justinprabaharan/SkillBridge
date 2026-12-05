from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.embedding_service import (
    EmbeddedChunk,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
)
from app.embeddings import EmbeddingProviderError, EmbeddingResult
from app.ingestion import ChunkingConfig
from app.models import Chunk, DocumentType
from app.persistence import (
    EmbeddingPersistenceService,
    DocumentVersionRecord,
    PostgreSQLPersistenceRepository,
    content_fingerprint,
)


class FakeEmbeddingProvider:
    def __init__(self, result: EmbeddingResult | Exception) -> None:
        self.result = result

    def embed(self, text: str) -> EmbeddingResult:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def embed_many(self, texts: Sequence[str]) -> tuple[EmbeddingResult, ...]:
        raise AssertionError("The orchestration service embeds chunks individually.")


def make_chunks(
    owner_id: str,
    document_id: str,
    sequences: tuple[int, ...] = (1,),
) -> list[Chunk]:
    return [
        Chunk(
            id=f"synthetic-chunk-{sequence}",
            document_id=document_id,
            owner_id=owner_id,
            document_type=DocumentType.RESUME,
            text=f"Synthetic chunk {sequence}",
            chunk_sequence=sequence,
            estimated_token_count=3,
            page_number=sequence,
            section=f"Section {sequence}",
            section_type="professional_experience",
            filename="synthetic-resume.txt",
            source_block_type="paragraph",
            source_start_offset=sequence * 10,
            source_end_offset=sequence * 10 + 5,
        )
        for sequence in sequences
    ]


def create_document_version(
    repository: PostgreSQLPersistenceRepository,
    owner_id: str,
    document_id: str,
) -> DocumentVersionRecord:
    repository.ensure_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
    )
    version, created = repository.ensure_version(
        owner_id,
        document_id,
        content_fingerprint(b"synthetic resume content"),
    )
    assert created is True
    return version


def make_embedded_chunk(
    chunk: Chunk,
    *,
    dimensions: int = 1024,
    value: float = 0.125,
) -> EmbeddedChunk:
    return EmbeddedChunk(
        document_id=chunk.document_id,
        document_version=1,
        chunk_id=chunk.id,
        chunk_index=chunk.chunk_sequence - 1,
        embedding=(value,) * dimensions,
        model_id="synthetic-embedding-model",
        dimensions=dimensions,
        chunking_config=ChunkingConfig(),
        preprocessing_version="synthetic-preprocessing-v1",
        input_tokens=3,
        generated_at=datetime.now(UTC),
    )


def make_persistence_service(
    provider: FakeEmbeddingProvider,
    repository: PostgreSQLPersistenceRepository,
) -> EmbeddingPersistenceService:
    orchestrator = EmbeddingOrchestrationService(
        provider,
        model_id="synthetic-embedding-model",
        dimensions=1024,
        max_chunks_per_operation=20,
        chunking_config=ChunkingConfig(),
    )
    return EmbeddingPersistenceService(orchestrator, repository)


def test_postgres_connection_reports_test_database_and_version(
    postgres_engine: Engine,
) -> None:
    with postgres_engine.connect() as connection:
        database, version = connection.execute(
            text("SELECT current_database(), version()")
        ).one()

    assert database == "skillbridge_test"
    assert version.startswith("PostgreSQL 17.")


def test_alembic_migration_installs_expected_schema_and_vector_extension(
    postgres_engine: Engine,
    postgres_migrated: None,
) -> None:
    with postgres_engine.connect() as connection:
        revision = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        extension = connection.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        ).scalar_one()
        tables = set(
            connection.execute(
                text(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public'
                      AND table_name IN (
                          'documents', 'document_versions', 'document_chunks',
                          'embeddings', 'embedding_operations'
                      )
                    """
                )
            ).scalars()
        )
        vector_type = connection.execute(
            text(
                """
                SELECT format_type(attribute.atttypid, attribute.atttypmod)
                FROM pg_attribute AS attribute
                JOIN pg_class AS relation ON relation.oid = attribute.attrelid
                WHERE relation.relname = 'embeddings'
                  AND attribute.attname = 'vector'
                  AND NOT attribute.attisdropped
                """
            )
        ).scalar_one()

    assert revision == "001_stage3a"
    assert extension == "vector"
    assert tables == {
        "documents",
        "document_versions",
        "document_chunks",
        "embeddings",
        "embedding_operations",
    }
    assert vector_type == "vector(1024)"


def test_document_creation_and_version_reuse(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    document = postgres_repository.ensure_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
    )
    duplicate_document = postgres_repository.ensure_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
    )
    version, created = postgres_repository.ensure_version(
        owner_id, document_id, content_fingerprint(b"synthetic resume content")
    )
    reused_version, created_again = postgres_repository.ensure_version(
        owner_id, document_id, content_fingerprint(b"synthetic resume content")
    )

    assert document == duplicate_document
    assert created is True
    assert created_again is False
    assert version == reused_version
    assert postgres_repository.get_version(owner_id, version.id) == version


def test_chunks_persist_metadata_and_read_in_sequence_order(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)
    chunks = make_chunks(owner_id, document_id, (3, 1, 2))
    postgres_repository.upsert_chunks(owner_id, version.id, chunks)

    persisted = postgres_repository.get_chunks(owner_id, version.id)

    assert [record.chunk_index for record in persisted] == [0, 1, 2]
    assert [record.external_chunk_id for record in persisted] == [
        "synthetic-chunk-1",
        "synthetic-chunk-2",
        "synthetic-chunk-3",
    ]
    assert persisted[0].page_number == 1
    assert persisted[0].section == "Section 1"
    assert persisted[0].source_start_offset == 10
    assert persisted[0].source_end_offset == 15
    assert persisted[0].filename == "synthetic-resume.txt"


def test_1024_dimensional_embedding_round_trips(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)
    chunk = make_chunks(owner_id, document_id)[0]
    postgres_repository.upsert_chunks(owner_id, version.id, [chunk])

    persisted = postgres_repository.persist_embeddings(
        owner_id,
        version.id,
        [make_embedded_chunk(chunk, value=0.25)],
    )
    with postgres_engine.connect() as connection:
        dimensions, vector_text = connection.execute(
            text(
                """
                SELECT embedding_dimensions, vector::text
                FROM embeddings
                WHERE document_version_id = :version_id
                """
            ),
            {"version_id": version.id},
        ).one()

    vector_values = [float(value) for value in vector_text.strip("[]").split(",")]
    assert persisted == 1
    assert dimensions == 1024
    assert len(vector_values) == 1024
    assert vector_values == [0.25] * 1024


def test_embedding_operation_records_success(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    chunks = make_chunks(owner_id, document_id)
    service = make_persistence_service(
        FakeEmbeddingProvider(
            EmbeddingResult(
                embedding=(0.25,) * 1024,
                input_tokens=3,
                model_id="synthetic-embedding-model",
                dimensions=1024,
                latency_ms=1,
            )
        ),
        postgres_repository,
    )
    version, created, _ = service.persist_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
        b"synthetic resume content",
        chunks,
    )

    operation = service.process_embeddings(owner_id, version.id, chunks)
    with postgres_engine.connect() as connection:
        status, expected, persisted = connection.execute(
            text(
                """
                SELECT status, expected_chunk_count, persisted_chunk_count
                FROM embedding_operations
                WHERE id = :operation_id
                """
            ),
            {"operation_id": operation.id},
        ).one()

    assert created is True
    assert operation.status == "succeeded"
    assert (status, expected, persisted) == ("succeeded", 1, 1)


def test_embedding_operation_records_provider_failure(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    chunks = make_chunks(owner_id, document_id)
    service = make_persistence_service(
        FakeEmbeddingProvider(EmbeddingProviderError("synthetic provider failure")),
        postgres_repository,
    )
    version, _, _ = service.persist_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
        b"synthetic resume content",
        chunks,
    )

    with pytest.raises(EmbeddingOperationError):
        service.process_embeddings(owner_id, version.id, chunks)

    with postgres_engine.connect() as connection:
        status, persisted, failure = connection.execute(
            text(
                """
                SELECT status, persisted_chunk_count, failure_status
                FROM embedding_operations
                WHERE document_version_id = :version_id
                """
            ),
            {"version_id": version.id},
        ).one()

    assert (status, persisted, failure) == (
        "failed",
        0,
        "embedding generation failed",
    )


def test_repository_rejects_access_by_another_owner(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)
    chunks = make_chunks(owner_id, document_id)
    postgres_repository.upsert_chunks(owner_id, version.id, chunks)

    with pytest.raises(KeyError, match="Document not found"):
        postgres_repository.ensure_document(
            "different-synthetic-owner",
            document_id,
            "synthetic-resume.txt",
            DocumentType.RESUME,
            "text/plain",
        )
    with pytest.raises(KeyError, match="Document version not found"):
        postgres_repository.get_version("different-synthetic-owner", version.id)
    with pytest.raises(KeyError, match="Document version not found"):
        postgres_repository.get_chunks("different-synthetic-owner", version.id)


def test_database_constraints_reject_invalid_document_and_chunk(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    with pytest.raises(IntegrityError):
        with postgres_engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO documents
                        (id, owner_id, filename, document_type, content_type, status)
                    VALUES
                        (:id, :owner_id, 'synthetic.txt', 'invalid', 'text/plain', 'active')
                    """
                ),
                {"id": document_id, "owner_id": owner_id},
            )

    version = create_document_version(postgres_repository, owner_id, document_id)
    with pytest.raises(IntegrityError):
        with postgres_engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO document_chunks
                        (id, external_chunk_id, document_id, document_version_id,
                         chunk_index, extracted_text, estimated_token_count,
                         source_start_offset, chunker_version, counting_strategy)
                    VALUES
                        (:id, 'synthetic-invalid-chunk', :document_id, :version_id,
                         -1, 'synthetic', 1, 0, 'synthetic-v1', 'synthetic-v1')
                    """
                ),
                {
                    "id": f"{version.id}:synthetic-invalid-chunk",
                    "document_id": document_id,
                    "version_id": version.id,
                },
            )


def test_failed_embedding_persistence_rolls_back_prior_rows(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)
    chunks = make_chunks(owner_id, document_id, (1, 2))
    postgres_repository.upsert_chunks(owner_id, version.id, chunks)

    with pytest.raises(ValueError, match="dimensions must be 1024"):
        postgres_repository.persist_embeddings(
            owner_id,
            version.id,
            [
                make_embedded_chunk(chunks[0]),
                make_embedded_chunk(chunks[1], dimensions=4),
            ],
        )

    with postgres_engine.connect() as connection:
        embedding_count = connection.execute(
            text(
                "SELECT count(*) FROM embeddings WHERE document_version_id = :version_id"
            ),
            {"version_id": version.id},
        ).scalar_one()

    assert embedding_count == 0
