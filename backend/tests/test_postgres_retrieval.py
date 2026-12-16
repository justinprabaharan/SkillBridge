from __future__ import annotations

import importlib.util
import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

import app.main as api
from app.catalog import PostgreSQLDocumentCatalog
from app.config import Settings
from app.database import create_database_engine, verify_integration_database
from app.embedding_service import EmbeddedChunk, EmbeddingOrchestrationService
from app.embeddings import EmbeddingProviderError, EmbeddingResult
from app.ingestion import ChunkingConfig
from app.models import Chunk, Document, DocumentType
from app.persistence import PostgreSQLPersistenceRepository, content_fingerprint
from app.providers import GenerationResult, MockProvider
from app.retrieval import HybridRetriever

MODEL_ID = "synthetic-embedding-model"
PREPROCESSING = "synthetic-preprocessing-v1"


def vec(*leading: float) -> tuple[float, ...]:
    return tuple(float(value) for value in leading) + (0.0,) * (1024 - len(leading))


class FixedEmbedder:
    model_id = MODEL_ID
    preprocessing_version = PREPROCESSING
    dimensions = 1024

    def __init__(self, vector: tuple[float, ...]) -> None:
        self.vector = vector

    def embed_query(self, query: str) -> tuple[float, ...]:
        return self.vector


@pytest.fixture
def owners(postgres_engine: Engine, postgres_migrated: None) -> Iterator[list[str]]:
    created: list[str] = []
    yield created
    with postgres_engine.begin() as connection:
        for owner_id in created:
            connection.execute(
                text("DELETE FROM documents WHERE owner_id = :owner_id"),
                {"owner_id": owner_id},
            )


def new_owner(owners: list[str]) -> str:
    owner_id = f"retrieval-owner-{uuid4()}"
    owners.append(owner_id)
    return owner_id


def seed(
    engine: Engine,
    owner_id: str,
    chunks: Sequence[tuple[str, tuple[float, ...] | None]],
    *,
    model_id: str = MODEL_ID,
) -> tuple[Document, str]:
    """Persist one document; each chunk is (text, vector or None for no embedding)."""
    document_id = f"retrieval-doc-{uuid4()}"
    document = Document(
        id=document_id,
        owner_id=owner_id,
        filename="synthetic.txt",
        document_type=DocumentType.RESUME,
        content_type="text/plain",
        created_at=datetime.now(UTC),
        chunks=[
            Chunk(
                id=f"{document_id}-c{index}",
                document_id=document_id,
                owner_id=owner_id,
                document_type=DocumentType.RESUME,
                text=chunk_text,
                chunk_sequence=index,
                filename="synthetic.txt",
            )
            for index, (chunk_text, _) in enumerate(chunks, start=1)
        ],
    )
    catalog = PostgreSQLDocumentCatalog(engine)
    catalog.save_document(document, content_fingerprint(document_id.encode()))
    version_id = catalog.get_document_version(owner_id, document_id)
    assert version_id is not None
    embedded = [
        EmbeddedChunk(
            document_id=document_id,
            document_version=1,
            chunk_id=chunk.id,
            chunk_index=chunk.chunk_sequence - 1,
            embedding=vector,
            model_id=model_id,
            dimensions=1024,
            chunking_config=ChunkingConfig(),
            preprocessing_version=PREPROCESSING,
            input_tokens=3,
            generated_at=datetime.now(UTC),
        )
        for chunk, (_, vector) in zip(document.chunks, chunks)
        if vector is not None
    ]
    PostgreSQLPersistenceRepository(engine).persist_embeddings(
        owner_id, version_id, embedded
    )
    return document, version_id


def search(
    engine: Engine,
    query_vector: tuple[float, ...],
    owner_id: str,
    document_id: str | None = None,
    top_k: int = 10,
):
    return PostgreSQLDocumentCatalog(engine).vector_search(
        query_vector,
        owner_id=owner_id,
        model_id=MODEL_ID,
        preprocessing_version=PREPROCESSING,
        top_k=top_k,
        document_id=document_id,
    )


def test_vector_search_orders_chunks_by_cosine_distance_in_the_database(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner = new_owner(owners)
    document, _ = seed(
        postgres_engine,
        owner,
        [
            ("far", vec(0, 0, 1)),
            ("near", vec(1, 0.1, 0)),
            ("orthogonal", vec(0, 1, 0)),
            ("exact", vec(1, 0, 0)),
        ],
    )

    result = search(postgres_engine, vec(1, 0, 0), owner, document.id)

    assert [hit.chunk.text for hit in result.hits] == [
        "exact",
        "near",
        "far",
        "orthogonal",
    ]
    distances = [hit.distance for hit in result.hits]
    assert distances == sorted(distances)
    assert distances[0] == pytest.approx(0.0, abs=1e-6)
    assert distances[-1] == pytest.approx(1.0, abs=1e-6)
    assert result.unembedded_chunks == 0


def test_vector_search_limits_results_to_top_k(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner = new_owner(owners)
    document, _ = seed(
        postgres_engine,
        owner,
        [(f"chunk {i}", vec(1, i / 10)) for i in range(5)],
    )

    result = search(postgres_engine, vec(1, 0), owner, document.id, top_k=2)

    assert [hit.chunk.text for hit in result.hits] == ["chunk 0", "chunk 1"]


def test_vector_search_never_returns_another_owners_chunks(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner, other = new_owner(owners), new_owner(owners)
    document, _ = seed(postgres_engine, owner, [("mine", vec(1))])
    seed(postgres_engine, other, [("theirs", vec(1))])

    own = search(postgres_engine, vec(1), owner)
    cross = search(postgres_engine, vec(1), other, document.id)

    assert [hit.chunk.text for hit in own.hits] == ["mine"]
    assert cross.hits == ()
    assert cross.unembedded_chunks == 0


def test_vector_search_excludes_stale_versions_and_deleted_documents(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner = new_owner(owners)
    stale, _ = seed(postgres_engine, owner, [("stale", vec(1))])
    deleted, _ = seed(postgres_engine, owner, [("deleted", vec(1))])
    current, _ = seed(postgres_engine, owner, [("current", vec(1))])
    PostgreSQLPersistenceRepository(postgres_engine).ensure_version(
        owner, stale.id, content_fingerprint(b"replacement version")
    )
    with postgres_engine.begin() as connection:
        connection.execute(
            text("UPDATE documents SET status = 'deleted' WHERE id = :id"),
            {"id": deleted.id},
        )

    result = search(postgres_engine, vec(1), owner)

    assert [hit.chunk.text for hit in result.hits] == ["current"]
    assert {hit.chunk.document_id for hit in result.hits} == {current.id}


def test_vector_search_reports_chunks_without_a_compatible_embedding(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner = new_owner(owners)
    document, _ = seed(
        postgres_engine,
        owner,
        [("usable", vec(1)), ("missing", None), ("zero", vec(0))],
    )
    wrong_model, _ = seed(
        postgres_engine, owner, [("other model", vec(1))], model_id="another-model"
    )

    result = search(postgres_engine, vec(1), owner, document.id)
    incompatible = search(postgres_engine, vec(1), owner, wrong_model.id)

    assert [hit.chunk.text for hit in result.hits] == ["usable"]
    assert result.unembedded_chunks == 2
    assert incompatible.hits == ()
    assert incompatible.unembedded_chunks == 1


def test_vector_search_treats_a_query_of_another_dimension_as_having_no_embeddings(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner = new_owner(owners)
    seed(postgres_engine, owner, [("chunk", vec(1))])

    result = search(postgres_engine, (1.0, 0.0, 0.0), owner)

    assert result.hits == ()
    assert result.unembedded_chunks == 1


def test_hybrid_retrieval_fuses_bm25_and_vector_candidates_from_postgresql(
    postgres_engine: Engine, owners: list[str]
) -> None:
    owner = new_owner(owners)
    document, _ = seed(
        postgres_engine,
        owner,
        [
            ("Deployed services on Amazon Web Services", vec(0, 1)),
            ("Kubernetes operator development", vec(1, 0)),
            ("Mentored junior engineers", vec(0, 0, 1)),
        ],
    )
    retriever = HybridRetriever(PostgreSQLDocumentCatalog(postgres_engine), FixedEmbedder(vec(0, 1)))

    result = retriever.retrieve(
        "Kubernetes", owner_id=owner, documents=[document], top_k=2
    )

    assert [chunk.text for chunk in result.chunks] == [
        "Kubernetes operator development",
        "Deployed services on Amazon Web Services",
    ]
    # The AWS chunk is a strong vector-only candidate (cosine distance 0.0);
    # D-1 requires such candidates to remain eligible evidence even though BM25
    # did not return them.  The orthogonal mentoring chunk is too far away.
    assert result.summary is not None
    assert result.summary.lexical_candidates == 1
    assert result.summary.vector_candidates == 3
    assert result.summary.degraded is False


def test_embeddings_persist_across_a_new_engine(
    postgres_engine: Engine,
    postgres_integration_url: SecretStr,
    owners: list[str],
) -> None:
    owner = new_owner(owners)
    document, _ = seed(postgres_engine, owner, [("persisted", vec(1))])
    restarted = create_database_engine(postgres_integration_url)
    try:
        result = search(restarted, vec(1), owner, document.id)
    finally:
        restarted.dispose()

    assert [hit.chunk.text for hit in result.hits] == ["persisted"]


def test_migration_upgrade_is_idempotent(postgres_migrated: None) -> None:
    config_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    config = Config(str(config_path))
    config.set_main_option("script_location", str(config_path.parent / "migrations"))
    config.config_file_name = None

    command.upgrade(config, "head")
    command.upgrade(config, "head")


def test_migration_downgrades_and_upgrades_inside_an_isolated_schema(
    postgres_integration_url: SecretStr,
    postgres_migrated: None,
) -> None:
    url = verify_integration_database(postgres_integration_url)
    schema = f"rag_migration_{uuid4().hex}"
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "001_stage3a_persistence.py"
    )
    spec = importlib.util.spec_from_file_location("migration_001", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    admin = create_database_engine(postgres_integration_url)
    isolated = create_engine(
        make_url(url.render_as_string(hide_password=False)),
        connect_args={"options": f"-csearch_path={schema},public"},
    )

    def tables(connection) -> set[str]:
        return set(
            connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = :schema"
                ),
                {"schema": schema},
            ).scalars()
        )

    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        with isolated.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert {"documents", "document_chunks", "embeddings"} <= tables(
                    connection
                )
                migration.downgrade()
                assert tables(connection) == set()
    finally:
        isolated.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


class KeywordEmbeddingProvider:
    """Maps cloud-related text to one axis; the first `fail_first` requests fail."""

    def __init__(self, fail_first: int = 0) -> None:
        self.fail_first = fail_first
        self.requests = 0

    def embed(self, text: str) -> EmbeddingResult:
        self.requests += 1
        if self.requests <= self.fail_first:
            raise EmbeddingProviderError("Bedrock embedding request timed out.")
        lowered = text.lower()
        cloud = "cloud" in lowered or "amazon" in lowered
        return EmbeddingResult(
            embedding=vec(1, 0) if cloud else vec(0, 1),
            input_tokens=3,
            model_id=MODEL_ID,
            dimensions=1024,
            latency_ms=1,
        )

    def embed_many(self, texts: Sequence[str]) -> tuple[EmbeddingResult, ...]:
        raise AssertionError("Chunks are embedded individually.")


def run_hybrid_chat(
    monkeypatch: pytest.MonkeyPatch,
    postgres_integration_url: SecretStr,
    provider: KeywordEmbeddingProvider,
    owner: str,
) -> tuple[dict, dict, list[str]]:
    monkeypatch.setattr(
        api,
        "settings",
        Settings.model_validate(
            {
                "_env_file": None,
                "document_store": "postgres",
                "database_url": postgres_integration_url,
                "retrieval_mode": "hybrid",
                "embedding_live_execution_enabled": True,
            }
        ),
    )
    monkeypatch.setattr(
        api,
        "build_embedding_orchestrator",
        lambda _settings: EmbeddingOrchestrationService(
            provider,
            model_id=MODEL_ID,
            dimensions=1024,
            max_chunks_per_operation=20,
            chunking_config=ChunkingConfig(),
        ),
    )
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    prompts: list[str] = []

    class Llm:
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            prompts.append(user_prompt)
            payload = json.loads(user_prompt)
            evidence = payload["retrieved_evidence"]
            if not evidence:
                return GenerationResult(
                    json.dumps({"insufficient_evidence": True, "claims": []}),
                    stop_reason="end_turn",
                )
            first = evidence[0]
            return GenerationResult(
                json.dumps(
                    {
                        "insufficient_evidence": False,
                        "claims": [
                            {
                                "text": "Grounded answer.",
                                "source": first["document"],
                                "anchor": first["quote"],
                                "source_chunk_ids": [first["chunk_id"]],
                            }
                        ],
                    }
                ),
                stop_reason="end_turn",
            )

    headers = {"X-Development-User": owner}
    application = api.create_app()

    async def direct_loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    with TestClient(direct_loopback) as client:
        resume = client.post(
            "/api/documents/resume",
            headers=headers,
            files={"file": ("resume.txt", b"Deployed services on Amazon Web Services.")},
        ).json()
        job = client.post(
            "/api/documents/jobs",
            headers=headers,
            files={"file": ("job.txt", b"The role requires cloud skills.")},
        ).json()
        analysis = client.post(
            f"/api/analysis/{job['id']}",
            headers=headers,
            params={"resume_id": resume["id"]},
        ).json()
        monkeypatch.setitem(api.app.state._state, "provider", Llm())
        chat = client.post(
            "/api/chat",
            headers=headers,
            json={
                "question": "cloud infrastructure",
                "resume_id": resume["id"],
                "job_id": job["id"],
                "analysis": analysis,
            },
        )
    assert chat.status_code == 200
    return resume, chat.json(), prompts


def test_upload_indexing_and_hybrid_chat_use_postgresql_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    postgres_engine: Engine,
    postgres_integration_url: SecretStr,
    owners: list[str],
) -> None:
    provider = KeywordEmbeddingProvider()
    owner = new_owner(owners)

    _, body, prompts = run_hybrid_chat(
        monkeypatch, postgres_integration_url, provider, owner
    )

    with postgres_engine.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT count(*) FROM embeddings e "
                "JOIN document_versions dv ON dv.id = e.document_version_id "
                "JOIN documents d ON d.id = dv.document_id "
                "WHERE d.owner_id = :owner"
            ),
            {"owner": owner},
        ).scalar_one()
    assert stored == 2
    # The resume chunk is a vector-only candidate.  Its cosine distance is below
    # the provisional relevance ceiling, so it may become evidence alongside the
    # job's lexical match.  A candidate-focused question would filter the job
    # chunk out; this general question keeps both selected documents.
    assert [item["filename"] for item in body["evidence"]] == ["resume.txt", "job.txt"]
    assert body["answer"] == "Grounded answer."
    assert body["retrieval"]["vector_candidates"] == 2
    assert body["retrieval"]["degraded"] is False
    assert provider.requests == 3
    assert "retrieved_evidence" in prompts[0]


def test_hybrid_chat_never_exposes_another_owners_documents(
    monkeypatch: pytest.MonkeyPatch,
    postgres_integration_url: SecretStr,
    owners: list[str],
) -> None:
    provider = KeywordEmbeddingProvider()

    _, first, _ = run_hybrid_chat(
        monkeypatch, postgres_integration_url, provider, new_owner(owners)
    )
    _, second, _ = run_hybrid_chat(
        monkeypatch, postgres_integration_url, provider, new_owner(owners)
    )

    first_documents = {item["document_id"] for item in first["evidence"]}
    second_documents = {item["document_id"] for item in second["evidence"]}
    assert first_documents
    assert second_documents
    assert first_documents.isdisjoint(second_documents)


def test_hybrid_chat_reports_degraded_retrieval_when_document_embedding_failed(
    monkeypatch: pytest.MonkeyPatch,
    postgres_integration_url: SecretStr,
    owners: list[str],
) -> None:
    provider = KeywordEmbeddingProvider(fail_first=2)

    _, body, _ = run_hybrid_chat(
        monkeypatch, postgres_integration_url, provider, new_owner(owners)
    )

    assert body["retrieval"]["vector_candidates"] == 0
    assert body["retrieval"]["unembedded_chunks"] == 2
    assert body["retrieval"]["degraded"] is True
    assert body["retrieval"]["lexical_candidates"] == 1
    assert body["evidence"]
