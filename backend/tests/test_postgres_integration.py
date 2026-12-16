from __future__ import annotations

from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier, Event
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

import app.main as api
from app.catalog import PostgreSQLDocumentCatalog
from app.config import Settings
from app.database import INTEGRATION_TEST_TARGETS
from app.embedding_service import (
    EmbeddedChunk,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
)
from app.embeddings import EmbeddingProviderError, EmbeddingResult
from app.ingestion import ChunkingConfig
from app.models import Chunk, DocumentType
from app.persistence import (
    EmbeddingOperationInProgressError,
    EmbeddingPersistenceService,
    DocumentVersionRecord,
    PostgreSQLPersistenceRepository,
    content_fingerprint,
)
from app.providers import MockProvider


def loopback_client_for(application: FastAPI) -> TestClient:
    async def direct_loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    return TestClient(direct_loopback)


class FakeEmbeddingProvider:
    def __init__(self, result: EmbeddingResult | Exception) -> None:
        self.result = result

    def embed(self, text: str) -> EmbeddingResult:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def embed_many(self, texts: Sequence[str]) -> tuple[EmbeddingResult, ...]:
        raise AssertionError("The orchestration service embeds chunks individually.")


class BlockingEmbeddingProvider(FakeEmbeddingProvider):
    def __init__(
        self,
        result: EmbeddingResult,
        entered: Event,
        release: Event,
    ) -> None:
        super().__init__(result)
        self.entered = entered
        self.release = release
        self.calls = 0

    def embed(self, text: str) -> EmbeddingResult:
        self.calls += 1
        self.entered.set()
        if not self.release.wait(timeout=10):
            raise AssertionError("The first embedding call was not released.")
        return super().embed(text)


class SequenceEmbeddingProvider(FakeEmbeddingProvider):
    def __init__(self, results: Sequence[EmbeddingResult | Exception]) -> None:
        super().__init__(results[0])
        self._results = list(results)
        self.calls = 0

    def embed(self, text: str) -> EmbeddingResult:
        result = self._results[self.calls]
        self.calls += 1
        if isinstance(result, Exception):
            raise result
        return result


class FailingEmbeddingPersistenceRepository(PostgreSQLPersistenceRepository):
    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int:
        raise RuntimeError("synthetic embedding persistence failure")


@pytest.fixture
def postgres_api_client(
    monkeypatch: pytest.MonkeyPatch,
    loopback_client: TestClient,
    postgres_engine: Engine,
) -> Iterator[TestClient]:
    overrides = api.app.dependency_overrides.copy()
    overrides[api.get_catalog] = lambda: PostgreSQLDocumentCatalog(postgres_engine)
    monkeypatch.setattr(api.app, "dependency_overrides", overrides)
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    yield loopback_client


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

    assert database == postgres_engine.url.database
    assert database in {name for _, name in INTEGRATION_TEST_TARGETS}
    assert version.startswith("PostgreSQL 17.")


def test_postgres_readiness_endpoint_reports_healthy_storage(
    postgres_api_client: TestClient,
) -> None:
    assert postgres_api_client.get("/api/health").status_code == 200
    response = postgres_api_client.get("/api/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


@pytest.mark.parametrize("document_type", ["resume", "job"])
def test_chat_rejects_analysis_after_persisted_version_changes(
    postgres_api_client: TestClient,
    postgres_engine: Engine,
    document_type: str,
) -> None:
    owner_id = f"integration-stale-analysis-{uuid4()}"
    headers = {"X-Development-User": owner_id}
    catalog = PostgreSQLDocumentCatalog(postgres_engine)

    try:
        resume = postgres_api_client.post(
            "/api/documents/resume",
            headers=headers,
            files={
                "file": ("resume.txt", b"Python engineer with PostgreSQL experience")
            },
        ).json()
        job = postgres_api_client.post(
            "/api/documents/jobs",
            headers=headers,
            files={"file": ("job.txt", b"Python role requiring PostgreSQL")},
        ).json()
        selected = resume if document_type == "resume" else job
        document_id = selected["id"]
        analysis_response = postgres_api_client.post(
            f"/api/analysis/{job['id']}",
            headers=headers,
            params={"resume_id": resume["id"]},
        )
        assert analysis_response.status_code == 200
        previous_version = catalog.get_document_version(owner_id, document_id)
        assert previous_version is not None

        updated_version, created = PostgreSQLPersistenceRepository(
            postgres_engine
        ).ensure_version(
            owner_id,
            document_id,
            content_fingerprint(f"independent {document_type} version".encode()),
        )
        assert created is True
        assert updated_version.is_current is True
        assert catalog.get_document_version(owner_id, document_id) != previous_version

        response = postgres_api_client.post(
            "/api/chat",
            headers=headers,
            json={
                "question": "What experience is relevant?",
                "resume_id": resume["id"],
                "job_id": job["id"],
                "analysis": analysis_response.json(),
            },
        )

        assert response.status_code == 409
        assert response.json()["detail"] == (
            "Analysis does not match the selected documents. Analyze the selected job again."
        )
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM documents WHERE owner_id = :owner_id"),
                {"owner_id": owner_id},
            )


def test_analysis_state_survives_restart_and_serves_chat(
    monkeypatch: pytest.MonkeyPatch,
    postgres_engine: Engine,
    postgres_integration_url: SecretStr,
) -> None:
    monkeypatch.setattr(
        api,
        "settings",
        Settings.model_validate(
            {
                "_env_file": None,
                "document_store": "postgres",
                "database_url": postgres_integration_url,
            }
        ),
    )
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    owner_id = f"integration-restart-{uuid4()}"
    headers = {"X-Development-User": owner_id}
    first_app = api.create_app()
    second_app = api.create_app()
    first_state: api.ApplicationState | None = None
    first_catalog: PostgreSQLDocumentCatalog | None = None
    first_pool: object | None = None
    second_catalog: PostgreSQLDocumentCatalog | None = None
    second_pool: object | None = None

    try:
        with loopback_client_for(first_app) as first_client:
            state: api.ApplicationState = first_app.state.runtime
            first_app_catalog: PostgreSQLDocumentCatalog = first_app.state.catalog
            first_state = state
            first_catalog = first_app_catalog
            first_pool = first_app_catalog.engine.pool
            resume = first_client.post(
                "/api/documents/resume",
                headers=headers,
                files={"file": ("resume.txt", b"Python engineer")},
            ).json()
            job = first_client.post(
                "/api/documents/jobs",
                headers=headers,
                files={"file": ("job.txt", b"Python role")},
            ).json()
            analysis_response = first_client.post(
                f"/api/analysis/{job['id']}",
                headers=headers,
                params={"resume_id": resume["id"]},
            )
            assert analysis_response.status_code == 200
            analysis = analysis_response.json()
            assert state.get_analysis(owner_id, resume["id"], job["id"]) is not None
            assert state.document_revision(owner_id, resume["id"]) == 0

        assert first_catalog is not None
        assert first_state is not None
        assert first_pool is not None
        assert first_catalog.engine.pool is not first_pool
        assert not hasattr(first_app.state, "catalog")
        assert not hasattr(first_app.state, "runtime")

        with loopback_client_for(second_app) as second_client:
            second_app_catalog: PostgreSQLDocumentCatalog = second_app.state.catalog
            second_catalog = second_app_catalog
            second_pool = second_app_catalog.engine.pool
            second_state: api.ApplicationState = second_app.state.runtime
            assert second_state is not first_state
            persisted = second_state.get_analysis(owner_id, resume["id"], job["id"])
            assert persisted is not None
            assert persisted.payload["generation_id"] == analysis["generation_id"]
            assert second_state.document_revision(owner_id, resume["id"]) == 0
            # Upload responses add per-document indexing status; the listing
            # contract returns documents only, so compare the shared fields.
            assert second_client.get("/api/documents", headers=headers).json() == [
                {key: value for key, value in document.items() if key != "indexing"}
                for document in (resume, job)
            ]
            chat = second_client.post(
                "/api/chat",
                headers=headers,
                json={
                    "question": "What experience is relevant?",
                    "resume_id": resume["id"],
                    "job_id": job["id"],
                    "analysis": analysis,
                },
            )
            assert chat.status_code == 200
            assert chat.json()["answer"]

        assert second_catalog is not None
        assert second_pool is not None
        assert second_catalog.engine.pool is not second_pool
        assert not hasattr(second_app.state, "catalog")
        assert not hasattr(second_app.state, "runtime")
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM documents WHERE owner_id = :owner_id"),
                {"owner_id": owner_id},
            )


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
                          'embeddings', 'embedding_operations', 'analyses',
                          'document_revisions'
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

    assert revision == "002_analysis_state"
    assert extension == "vector"
    assert tables == {
        "documents",
        "document_versions",
        "document_chunks",
        "embeddings",
        "embedding_operations",
        "analyses",
        "document_revisions",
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


def test_concurrent_distinct_versions_leave_one_current(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    postgres_repository.ensure_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
    )

    start = Barrier(2)

    def create_version(content: bytes) -> DocumentVersionRecord:
        start.wait()
        version, _ = postgres_repository.ensure_version(
            owner_id, document_id, content_fingerprint(content)
        )
        return version

    with ThreadPoolExecutor(max_workers=2) as executor:
        versions = list(
            executor.map(
                create_version, (b"first synthetic version", b"second version")
            )
        )

    assert sorted(version.version_number for version in versions) == [1, 2]
    stored_versions = [
        postgres_repository.get_version(owner_id, version.id) for version in versions
    ]
    current_versions = [version for version in stored_versions if version.is_current]
    assert len(current_versions) == 1
    assert current_versions[0].version_number == 2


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


def test_postgres_partial_embeddings_are_persisted_before_failure(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    chunks = make_chunks(owner_id, document_id, sequences=(1, 2))
    success = EmbeddingResult(
        embedding=(0.25,) * 1024,
        input_tokens=3,
        model_id="synthetic-embedding-model",
        dimensions=1024,
        latency_ms=1,
    )
    provider = SequenceEmbeddingProvider(
        [success, EmbeddingProviderError("synthetic provider failure")]
    )
    service = make_persistence_service(provider, postgres_repository)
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

    compatible = postgres_repository.compatible_chunk_ids(
        owner_id,
        version.id,
        service.orchestrator.model_id,
        service.orchestrator.preprocessing_version,
    )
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

    assert compatible == {f"{version.id}:{chunks[0].id}"}
    assert (status, persisted, failure) == (
        "failed",
        1,
        "embedding generation failed",
    )


def test_postgres_operation_is_finalized_when_persistence_fails(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    chunks = make_chunks(owner_id, document_id)
    repository = FailingEmbeddingPersistenceRepository(postgres_repository.engine)
    provider = FakeEmbeddingProvider(
        EmbeddingResult(
            embedding=(0.25,) * 1024,
            input_tokens=3,
            model_id="synthetic-embedding-model",
            dimensions=1024,
            latency_ms=1,
        )
    )
    service = make_persistence_service(provider, repository)
    version, _, _ = service.persist_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
        b"synthetic resume content",
        chunks,
    )

    with pytest.raises(RuntimeError, match="synthetic embedding persistence failure"):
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
        "embedding persistence failed",
    )


def test_postgres_stale_recovery_is_scoped_to_the_started_scope(
    postgres_engine: Engine,
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)
    first = postgres_repository.start(owner_id, version.id, "model-a", "pre-v1", 1)
    other = postgres_repository.start(owner_id, version.id, "model-b", "pre-v1", 1)
    replacement = postgres_repository.start(
        owner_id, version.id, "model-a", "pre-v1", 1
    )

    with postgres_engine.connect() as connection:
        rows = {
            row["id"]: (row["status"], row["failure_status"])
            for row in connection.execute(
                text(
                    """
                    SELECT id, status, failure_status
                    FROM embedding_operations
                    WHERE document_version_id = :version_id
                    """
                ),
                {"version_id": version.id},
            )
            .mappings()
            .all()
        }

    assert rows[first.id] == ("failed", "embedding operation interrupted")
    assert rows[other.id] == ("running", None)
    assert rows[replacement.id] == ("running", None)


def test_postgres_indexing_lock_rejects_concurrent_same_scope(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    chunks = make_chunks(owner_id, document_id)
    result = EmbeddingResult(
        embedding=(0.25,) * 1024,
        input_tokens=3,
        model_id="synthetic-embedding-model",
        dimensions=1024,
        latency_ms=1,
    )
    entered = Event()
    release = Event()
    provider = BlockingEmbeddingProvider(result, entered, release)
    service = make_persistence_service(provider, postgres_repository)
    version, _, _ = service.persist_document(
        owner_id,
        document_id,
        "synthetic-resume.txt",
        DocumentType.RESUME,
        "text/plain",
        b"synthetic resume content",
        chunks,
    )

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            service.process_embeddings, owner_id, version.id, chunks
        )
        assert entered.wait(timeout=10)
        with pytest.raises(EmbeddingOperationInProgressError):
            service.process_embeddings(owner_id, version.id, chunks)
        assert provider.calls == 1
        release.set()
        operation = future.result(timeout=10)

    assert operation.status == "succeeded"
    assert provider.calls == 1


def test_postgres_indexing_lock_allows_a_different_scope(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)

    with postgres_repository.indexing_lock(
        owner_id, version.id, "model-a", "raw_chunk_text_v1"
    ) as first:
        with postgres_repository.indexing_lock(
            owner_id, version.id, "model-b", "raw_chunk_text_v1"
        ) as different_model:
            assert first is True
            assert different_model is True
        with postgres_repository.indexing_lock(
            owner_id, version.id, "model-a", "different-preprocessing"
        ) as different_preprocessing:
            assert different_preprocessing is True

    with postgres_repository.indexing_lock(
        owner_id, version.id, "model-a", "raw_chunk_text_v1"
    ) as reacquired:
        assert reacquired is True


def test_postgres_indexing_lock_releases_after_body_exception(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)

    with pytest.raises(RuntimeError, match="synthetic lock body failure"):
        with postgres_repository.indexing_lock(
            owner_id, version.id, "model-a", "raw_chunk_text_v1"
        ) as acquired:
            assert acquired is True
            raise RuntimeError("synthetic lock body failure")

    with postgres_repository.indexing_lock(
        owner_id, version.id, "model-a", "raw_chunk_text_v1"
    ) as reacquired:
        assert reacquired is True


def test_postgres_indexing_lock_reacquires_across_pool_connections(
    postgres_repository: PostgreSQLPersistenceRepository,
    postgres_owner_document: tuple[str, str],
) -> None:
    owner_id, document_id = postgres_owner_document
    version = create_document_version(postgres_repository, owner_id, document_id)

    for _ in range(10):
        with postgres_repository.indexing_lock(
            owner_id, version.id, "model-a", "raw_chunk_text_v1"
        ) as acquired:
            assert acquired is True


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
