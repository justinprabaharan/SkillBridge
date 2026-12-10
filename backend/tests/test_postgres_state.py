from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.analysis_state import (
    AnalysisStateConflict,
    InMemoryAnalysisState,
    PostgreSQLAnalysisState,
)


@pytest.fixture
def owner_documents(postgres_engine: Engine, postgres_migrated: None) -> Iterator[dict[str, str]]:
    owner = f"state-owner-{uuid4()}"
    resume_id = f"state-resume-{uuid4()}"
    job_id = f"state-job-{uuid4()}"
    with postgres_engine.begin() as connection:
        for document_id, document_type in ((resume_id, "resume"), (job_id, "job")):
            connection.execute(
                text(
                    """
                    INSERT INTO documents
                        (id, owner_id, filename, document_type, content_type, status)
                    VALUES
                        (:id, :owner_id, :filename, :document_type, 'text/plain', 'active')
                    """
                ),
                {
                    "id": document_id,
                    "owner_id": owner,
                    "filename": f"{document_type}.txt",
                    "document_type": document_type,
                },
            )
    try:
        yield {"owner": owner, "resume": resume_id, "job": job_id}
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM documents WHERE owner_id = :owner_id"),
                {"owner_id": owner},
            )


def payload(generation: str = "generation-1") -> dict[str, object]:
    return {"generation_id": generation, "requirements": []}


def save(
    repository: PostgreSQLAnalysisState,
    documents: dict[str, str],
    generation: str = "generation-1",
) -> None:
    repository.register_document(documents["owner"], documents["resume"])
    repository.register_document(documents["owner"], documents["job"])
    repository.save(
        documents["owner"],
        documents["resume"],
        documents["job"],
        payload(generation),
        ("resume-version", 0),
        ("job-version", 0),
    )


def test_analysis_survives_a_new_repository_instance(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    first = PostgreSQLAnalysisState(postgres_engine)
    save(first, owner_documents)

    restarted = PostgreSQLAnalysisState(postgres_engine)
    stored = restarted.get(
        owner_documents["owner"], owner_documents["resume"], owner_documents["job"]
    )

    assert stored is not None
    assert stored.payload["generation_id"] == "generation-1"
    assert stored.resume_version_id == "resume-version"
    assert stored.revision == 1


def test_concurrent_analysis_updates_have_monotonic_revisions(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    repository.register_document(owner_documents["owner"], owner_documents["resume"])
    repository.register_document(owner_documents["owner"], owner_documents["job"])

    def update(index: int) -> int:
        stored = repository.save(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
            payload(f"generation-{index}"),
            ("resume-version", 0),
            ("job-version", 0),
        )
        return stored.revision

    with ThreadPoolExecutor(max_workers=8) as pool:
        revisions = list(pool.map(update, range(12)))

    assert sorted(revisions) == list(range(1, 13))
    stored = repository.get(
        owner_documents["owner"], owner_documents["resume"], owner_documents["job"]
    )
    assert stored is not None
    assert stored.revision == 12


def test_document_revision_is_monotonic_and_concurrency_safe(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    repository.register_document(owner_documents["owner"], owner_documents["resume"])

    assert repository.document_revision(
        owner_documents["owner"], owner_documents["resume"]
    ) == 0

    with ThreadPoolExecutor(max_workers=8) as pool:
        revisions = list(
            pool.map(
                lambda _: repository.bump_document_revision(
                    owner_documents["owner"], owner_documents["resume"]
                ),
                range(10),
            )
        )

    assert sorted(revisions) == list(range(1, 11))


def test_stale_snapshot_cannot_overwrite_a_newer_revision(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    save(repository, owner_documents)
    repository.bump_document_revision(
        owner_documents["owner"], owner_documents["resume"]
    )

    with pytest.raises(AnalysisStateConflict):
        repository.save(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
            payload("stale-generation"),
            ("resume-version", 0),
            ("job-version", 0),
        )

    stored = repository.get(
        owner_documents["owner"],
        owner_documents["resume"],
        owner_documents["job"],
    )
    assert stored is not None
    assert stored.payload["generation_id"] == "generation-1"
    assert stored.revision == 1


def test_invalidated_document_rejects_a_stale_analysis(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    save(repository, owner_documents)
    repository.invalidate_document(
        owner_documents["owner"], owner_documents["resume"]
    )

    with pytest.raises(AnalysisStateConflict):
        repository.save(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
            payload("stale-generation"),
            ("resume-version", 0),
            ("job-version", 0),
        )

    assert (
        repository.get(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
        )
        is None
    )


def test_invalidation_removes_analyses_and_bumps_revision(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    save(repository, owner_documents)

    revision = repository.invalidate_document(
        owner_documents["owner"], owner_documents["resume"]
    )

    assert revision == 1
    assert (
        repository.get(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
        )
        is None
    )


def test_ownership_isolation_and_wrong_owner_cannot_bump(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    save(repository, owner_documents)
    other_owner = f"other-{uuid4()}"

    assert (
        repository.get(
            other_owner, owner_documents["resume"], owner_documents["job"]
        )
        is None
    )
    assert (
        repository.invalidate_document(other_owner, owner_documents["resume"]) == 0
    )
    assert (
        repository.document_revision(
            owner_documents["owner"], owner_documents["resume"]
        )
        == 0
    )
    assert (
        repository.get(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
        )
        is not None
    )


def test_failed_save_rolls_back(
    postgres_engine: Engine,
    postgres_migrated: None,
    owner_documents: dict[str, str],
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    repository.register_document(owner_documents["owner"], owner_documents["resume"])
    repository.register_document(owner_documents["owner"], owner_documents["job"])
    with pytest.raises(TypeError):
        repository.save(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
            {"bad": object()},
            ("resume-version", 0),
            ("job-version", 0),
        )

    assert (
        repository.get(
            owner_documents["owner"],
            owner_documents["resume"],
            owner_documents["job"],
        )
        is None
    )


def test_missing_resources_return_empty_state(
    postgres_engine: Engine, postgres_migrated: None
) -> None:
    repository = PostgreSQLAnalysisState(postgres_engine)
    assert repository.get("missing", "missing", "missing") is None
    assert repository.document_revision("missing", "missing") == 0


def test_in_memory_state_preserves_ownership_isolation() -> None:
    repository = InMemoryAnalysisState()
    repository.register_document("owner-a", "resume")
    repository.save(
        "owner-a", "resume", "job", payload(), ("resume-version", 0), ("job-version", 0)
    )

    assert repository.get("owner-b", "resume", "job") is None
    assert repository.document_revision("owner-b", "resume") == 0
    assert repository.invalidate_document("owner-b", "resume") == 0
    assert repository.get("owner-a", "resume", "job") is not None
