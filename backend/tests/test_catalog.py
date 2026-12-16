import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, OperationalError

import app.main as api
from app.catalog import (
    DocumentCatalog,
    InMemoryDocumentCatalog,
    PostgreSQLDocumentCatalog,
    build_document_catalog,
)
from app.config import Settings
from app.models import Chunk, Document, DocumentType
from app.persistence import content_fingerprint
from app.providers import MockProvider
from app.store import ChunkStore

TEXTS = {
    "resume": [
        "Built Python and FastAPI services for logistics platforms.",
        "Managed PostgreSQL databases and wrote SQL migrations.",
        "Led a team of five engineers; mentored juniors.",
    ],
    "job": [
        "Requires Python experience and PostgreSQL knowledge.",
        "Experience with Kubernetes and AWS is a plus.",
    ],
}


def test_postgres_store_requires_an_explicit_database_url() -> None:
    settings = Settings.model_validate(
        {"document_store": "postgres", "database_url": None}
    )

    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        build_document_catalog(settings)


def test_import_does_not_create_postgres_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORE", "postgres")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://test:test@127.0.0.1:5434/skillbridge_test"
    )
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sqlalchemy; "
            "sqlalchemy.create_engine = lambda *a, **k: (_ for _ in ()).throw("
            "AssertionError('engine created during import')); "
            "import app.main",
        ],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_lifespan_creates_and_disposes_postgres_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Mock(spec=Engine)
    settings = Settings.model_validate(
        {
            "_env_file": None,
            "document_store": "postgres",
            "database_url": SecretStr(
                "postgresql+psycopg://test:test@127.0.0.1:5434/skillbridge_test"
            ),
        }
    )
    monkeypatch.setattr(api, "settings", settings)
    monkeypatch.setattr(
        "app.catalog.create_database_engine", lambda url, **kwargs: engine
    )

    with TestClient(api.app) as client:
        assert isinstance(api.app.state.catalog, PostgreSQLDocumentCatalog)
        assert client.get("/api/health").status_code == 200
        engine.dispose.assert_not_called()

    engine.dispose.assert_called_once_with()
    assert not hasattr(api.app.state, "catalog")


def test_lifespan_disposes_catalog_when_client_context_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = Mock(spec=DocumentCatalog)
    monkeypatch.setattr(api, "build_document_catalog", lambda settings: catalog)

    with pytest.raises(RuntimeError, match="test failure"):
        with TestClient(api.app):
            raise RuntimeError("test failure")

    catalog.close.assert_called_once_with()
    assert not hasattr(api.app.state, "catalog")


def test_lifespan_creates_fresh_memory_catalog_on_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api,
        "settings",
        Settings.model_validate({"_env_file": None, "document_store": "memory"}),
    )
    with TestClient(api.app):
        first = api.app.state.catalog
        first_state = api.app.state.runtime
        assert isinstance(first, InMemoryDocumentCatalog)
        first_state.analyses[("owner", "resume", "job")] = {"generation_id": "old"}
        first_state.document_versions["resume"] = 3

    assert first_state.analyses == {}
    assert first_state.document_versions == {}
    assert not hasattr(api.app.state, "runtime")
    with TestClient(api.app):
        assert isinstance(api.app.state.catalog, InMemoryDocumentCatalog)
        assert api.app.state.catalog is not first
        assert api.app.state.runtime.analyses == {}
        assert api.app.state.runtime.document_versions == {}


def test_memory_app_instances_do_not_share_documents_or_analyses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api,
        "settings",
        Settings.model_validate({"_env_file": None, "document_store": "memory"}),
    )
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    owner_id = "isolated-memory-owner"
    first_app = api.create_app()
    second_app = api.create_app()
    for application in (first_app, second_app):
        application.dependency_overrides[api.get_current_owner_id] = lambda: owner_id

    with TestClient(first_app) as first_client:
        first_catalog = first_app.state.catalog
        first_state = first_app.state.runtime
        resume = first_client.post(
            "/api/documents/resume",
            files={
                "file": ("resume.txt", b"Python engineer with PostgreSQL experience")
            },
        ).json()
        job = first_client.post(
            "/api/documents/jobs",
            files={"file": ("job.txt", b"Python role requiring PostgreSQL")},
        ).json()
        analysis = first_client.post(
            f"/api/analysis/{job['id']}",
            params={"resume_id": resume["id"]},
        )
        assert analysis.status_code == 200
        assert first_state.analyses
        assert first_state.document_versions

    assert first_catalog.list_documents(owner_id) == []
    assert first_state.analyses == {}
    assert first_state.document_versions == {}
    assert not hasattr(first_app.state, "catalog")
    assert not hasattr(first_app.state, "runtime")

    with TestClient(second_app) as second_client:
        assert second_app.state.catalog is not first_catalog
        assert second_app.state.runtime is not first_state
        assert second_app.state.runtime.analyses == {}
        assert second_app.state.runtime.document_versions == {}
        assert second_client.get("/api/documents").json() == []


def test_catalog_readiness(catalog: DocumentCatalog) -> None:
    assert catalog.check_ready() is True


def test_readiness_reports_unavailable_postgres_without_affecting_liveness(
    monkeypatch: pytest.MonkeyPatch,
    loopback_client: TestClient,
) -> None:
    engine = Mock(spec=Engine)
    engine.connect.side_effect = OperationalError(
        "SELECT 1", {}, Exception("host=db password=synthetic-secret")
    )
    catalog = PostgreSQLDocumentCatalog(engine)
    overrides = api.app.dependency_overrides.copy()
    overrides[api.get_catalog] = lambda: catalog
    monkeypatch.setattr(api.app, "dependency_overrides", overrides)

    liveness = loopback_client.get("/api/health")
    readiness = loopback_client.get("/api/ready")

    assert liveness.status_code == 200
    assert liveness.json()["status"] == "ok"
    assert readiness.status_code == 503
    assert readiness.json() == {"detail": "Document storage is unavailable."}
    assert "synthetic-secret" not in readiness.text


def test_lifespan_reports_missing_postgres_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        api,
        "settings",
        Settings.model_validate(
            {"_env_file": None, "document_store": "postgres", "database_url": None}
        ),
    )

    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        with TestClient(api.app):
            pass


def make_document(
    owner_id: str,
    document_type: DocumentType = DocumentType.RESUME,
    created_at: datetime | None = None,
) -> Document:
    document_id = str(uuid4())
    chunks = [
        Chunk(
            id=f"{document_id}-{index + 1}",
            document_id=document_id,
            owner_id=owner_id,
            document_type=document_type,
            text=chunk_text,
            chunk_sequence=index + 1,
            estimated_token_count=len(chunk_text.split()),
            page_number=index + 1,
            section="Experience",
            section_type="professional_experience",
            filename="doc.txt",
            source_block_type="paragraph",
            source_start_offset=index * 100,
            source_end_offset=index * 100 + len(chunk_text),
            start_offset=index * 100,
            end_offset=index * 100 + len(chunk_text),
        )
        for index, chunk_text in enumerate(TEXTS[document_type.value])
    ]
    return Document(
        id=document_id,
        owner_id=owner_id,
        filename="doc.txt",
        document_type=document_type,
        content_type="text/plain",
        created_at=created_at or datetime.now(timezone.utc),
        chunks=chunks,
    )


def save(catalog: DocumentCatalog, document: Document) -> None:
    catalog.save_document(document, content_fingerprint(document.id.encode()))


@pytest.fixture
def owner_id() -> str:
    return f"catalog-owner-{uuid4()}"


@pytest.fixture(params=["memory", "postgres"])
def catalog(request: pytest.FixtureRequest, owner_id: str) -> Iterator[DocumentCatalog]:
    if request.param == "memory":
        yield InMemoryDocumentCatalog()
        return
    engine: Engine = request.getfixturevalue("postgres_engine")
    request.getfixturevalue("postgres_migrated")
    yield PostgreSQLDocumentCatalog(engine)
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM documents WHERE owner_id LIKE :prefix"),
            {"prefix": f"{owner_id}%"},
        )


def test_saved_document_round_trips_with_chunk_provenance(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    document = make_document(owner_id)
    save(catalog, document)

    loaded = catalog.get_document(owner_id, document.id)

    assert loaded is not None
    assert loaded.model_dump() == document.model_dump()
    assert loaded.chunks == document.chunks


def test_list_documents_is_ordered_and_owner_scoped(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    now = datetime.now(timezone.utc)
    later = make_document(owner_id, DocumentType.JOB, now)
    earlier = make_document(owner_id, DocumentType.RESUME, now - timedelta(minutes=1))
    other = make_document(f"{owner_id}-other")
    for document in (later, earlier, other):
        save(catalog, document)

    assert [d.id for d in catalog.list_documents(owner_id)] == [earlier.id, later.id]


def test_other_owner_cannot_read_search_or_delete_document(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    document = make_document(owner_id)
    save(catalog, document)
    intruder = f"{owner_id}-intruder"

    assert catalog.get_document(intruder, document.id) is None
    assert catalog.list_documents(intruder) == []
    assert catalog.search("Python", owner_id=intruder) == []
    assert catalog.delete_document(intruder, document.id) is False
    assert catalog.get_document(owner_id, document.id) is not None


@pytest.mark.parametrize(
    "query",
    ["Python PostgreSQL", "kubernetes aws", "team engineers", "unmatched zzz", ""],
)
def test_search_ranking_matches_in_memory_bm25(
    catalog: DocumentCatalog, owner_id: str, query: str
) -> None:
    resume = make_document(owner_id, DocumentType.RESUME)
    job = make_document(owner_id, DocumentType.JOB)
    baseline = ChunkStore()
    for document in (resume, job):
        save(catalog, document)
        baseline.add(document.chunks)

    for kwargs in (
        {},
        {"document_type": DocumentType.JOB},
        {"document_id": resume.id},
    ):
        expected = baseline.search(query, top_k=3, owner_id=owner_id, **kwargs)
        assert catalog.search(query, top_k=3, owner_id=owner_id, **kwargs) == expected


def test_search_returns_provenance_of_matching_chunk(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    document = make_document(owner_id)
    save(catalog, document)

    [hit] = catalog.search(
        "PostgreSQL", owner_id=owner_id, document_id=document.id, top_k=1
    )

    assert hit.id == f"{document.id}-2"
    assert (hit.document_id, hit.page_number, hit.section_type) == (
        document.id,
        2,
        "professional_experience",
    )
    assert hit.source_start_offset == 100


def test_search_is_empty_for_unknown_document(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    assert catalog.search("Python", owner_id=owner_id, document_id="missing") == []


def test_delete_removes_document_and_its_chunks(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    document = make_document(owner_id)
    save(catalog, document)

    assert catalog.delete_document(owner_id, document.id) is True

    assert catalog.get_document(owner_id, document.id) is None
    assert catalog.search("Python", owner_id=owner_id) == []
    assert catalog.delete_document(owner_id, document.id) is False


def test_save_rejects_chunk_owned_by_another_owner(
    catalog: DocumentCatalog, owner_id: str
) -> None:
    document = make_document(owner_id)
    document.chunks[0] = document.chunks[0].model_copy(
        update={"owner_id": f"{owner_id}-other"}
    )

    with pytest.raises(ValueError):
        save(catalog, document)

    assert catalog.get_document(owner_id, document.id) is None


def test_failed_save_leaves_no_partial_document(
    postgres_engine: Engine, postgres_migrated: None, owner_id: str
) -> None:
    catalog = PostgreSQLDocumentCatalog(postgres_engine)
    document = make_document(owner_id)
    document.chunks[1] = document.chunks[1].model_copy(update={"chunk_sequence": 1})
    try:
        with pytest.raises(IntegrityError):
            save(catalog, document)

        assert catalog.get_document(owner_id, document.id) is None
        with postgres_engine.connect() as connection:
            remaining = connection.execute(
                text("SELECT count(*) FROM documents WHERE id = :id"),
                {"id": document.id},
            ).scalar_one()
        assert remaining == 0
    finally:
        catalog.delete_document(owner_id, document.id)


def test_only_current_document_version_is_searchable(
    postgres_engine: Engine, postgres_migrated: None, owner_id: str
) -> None:
    catalog = PostgreSQLDocumentCatalog(postgres_engine)
    document = make_document(owner_id)
    save(catalog, document)
    try:
        with postgres_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE document_versions SET is_current = FALSE "
                    "WHERE document_id = :id"
                ),
                {"id": document.id},
            )

        assert catalog.search("Python", owner_id=owner_id) == []
        assert catalog.get_document(owner_id, document.id) is not None
        assert catalog.get_document(owner_id, document.id).chunks == []  # type: ignore[union-attr]
    finally:
        catalog.delete_document(owner_id, document.id)


@pytest.fixture
def api_client(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    loopback_client: TestClient,
    catalog: DocumentCatalog,
) -> TestClient:
    overrides = api.app.dependency_overrides.copy()
    overrides[api.get_catalog] = lambda: catalog
    monkeypatch.setattr(api.app, "dependency_overrides", overrides)
    return loopback_client


def test_api_lifecycle_uses_catalog_and_survives_process_restart(
    api_client: TestClient, catalog: DocumentCatalog, owner_id: str
) -> None:
    headers = {"X-Development-User": owner_id}
    resume = api_client.post(
        "/api/documents/resume",
        headers=headers,
        files={"file": ("resume.txt", b"Python engineer with PostgreSQL experience")},
    ).json()
    job = api_client.post(
        "/api/documents/jobs",
        headers=headers,
        files={"file": ("job.txt", b"Requires Python and Kubernetes")},
    ).json()
    analysis = api_client.post(
        f"/api/analysis/{job['id']}",
        headers=headers,
        params={"resume_id": resume["id"]},
    )
    chat = api_client.post(
        "/api/chat",
        headers=headers,
        json={
            "question": "PostgreSQL experience",
            "resume_id": resume["id"],
            "job_id": job["id"],
            "analysis": analysis.json(),
        },
    )

    assert analysis.status_code == chat.status_code == 200
    assert resume["id"] in {item["document_id"] for item in chat.json()["evidence"]}
    listed = api_client.get("/api/documents", headers=headers).json()
    assert [d["id"] for d in listed] == [resume["id"], job["id"]]
    assert listed[0]["chunks"] == resume["chunks"]
    assert (
        api_client.get(
            "/api/documents", headers={"X-Development-User": "someone-else"}
        ).json()
        == []
    )

    assert (
        api_client.delete(f"/api/documents/{resume['id']}", headers=headers).status_code
        == 204
    )
    assert catalog.get_document(owner_id, resume["id"]) is None
    assert (
        api_client.delete(f"/api/documents/{resume['id']}", headers=headers).status_code
        == 404
    )


def test_upload_reports_storage_outage_without_leaking_details(
    monkeypatch: pytest.MonkeyPatch, loopback_client: TestClient
) -> None:
    class UnavailableCatalog(InMemoryDocumentCatalog):
        def save_document(self, document: Document, content_fingerprint: str) -> None:
            raise OperationalError(
                "SELECT secret", {}, Exception("host=db password=hunter2")
            )

    overrides = api.app.dependency_overrides.copy()
    overrides[api.get_catalog] = UnavailableCatalog
    monkeypatch.setattr(api.app, "dependency_overrides", overrides)

    response = loopback_client.post(
        "/api/documents/resume", files={"file": ("resume.txt", b"Python engineer")}
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "Document storage is unavailable."}
