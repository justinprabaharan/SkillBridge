"""Durable analysis/session state and document revision counters.

Analyses and the document revision used to detect stale analyses are shared
state: they must survive restarts and be consistent across multiple workers.
The in-memory implementation keeps the local demo behaviour; the PostgreSQL
implementation is transactional and uses row locks/upserts for monotonic
revisions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import Engine

AnalysisKey = tuple[str, str, str]


class AnalysisStateConflict(RuntimeError):
    """The documents changed before the analysis could be stored."""


@dataclass(frozen=True)
class StoredAnalysis:
    owner_id: str
    resume_id: str
    job_id: str
    payload: Mapping[str, Any]
    revision: int
    resume_version_id: str
    resume_revision: int
    job_version_id: str
    job_revision: int


class AnalysisStateRepository(Protocol):
    def save(
        self,
        owner_id: str,
        resume_id: str,
        job_id: str,
        payload: Mapping[str, Any],
        resume_snapshot: tuple[str, int],
        job_snapshot: tuple[str, int],
    ) -> StoredAnalysis: ...

    def get(self, owner_id: str, resume_id: str, job_id: str) -> StoredAnalysis | None: ...

    def register_document(self, owner_id: str, document_id: str) -> int: ...

    def invalidate_document(self, owner_id: str, document_id: str) -> int: ...

    def document_revision(self, owner_id: str, document_id: str) -> int: ...

    def clear(self) -> None: ...


class InMemoryAnalysisState:
    """Process-local state used by the memory document store and tests."""

    def __init__(self) -> None:
        self.analyses: dict[AnalysisKey, dict[str, Any]] = {}
        self.document_versions: dict[str, int] = {}
        self.analysis_versions: dict[
            AnalysisKey, tuple[tuple[str, int], tuple[str, int]]
        ] = {}
        self._document_owners: dict[str, str] = {}

    def save(
        self,
        owner_id: str,
        resume_id: str,
        job_id: str,
        payload: Mapping[str, Any],
        resume_snapshot: tuple[str, int],
        job_snapshot: tuple[str, int],
    ) -> StoredAnalysis:
        key = (owner_id, resume_id, job_id)
        stored = dict(payload)
        self.analyses[key] = stored
        self.analysis_versions[key] = (resume_snapshot, job_snapshot)
        return self._stored(key, stored, resume_snapshot, job_snapshot)

    def get(self, owner_id: str, resume_id: str, job_id: str) -> StoredAnalysis | None:
        key = (owner_id, resume_id, job_id)
        payload = self.analyses.get(key)
        versions = self.analysis_versions.get(key)
        if payload is None or versions is None:
            return None
        return self._stored(key, payload, versions[0], versions[1])

    def _stored(
        self,
        key: AnalysisKey,
        payload: Mapping[str, Any],
        resume_snapshot: tuple[str, int],
        job_snapshot: tuple[str, int],
    ) -> StoredAnalysis:
        return StoredAnalysis(
            owner_id=key[0],
            resume_id=key[1],
            job_id=key[2],
            payload=payload,
            revision=len(self.analyses),
            resume_version_id=resume_snapshot[0],
            resume_revision=resume_snapshot[1],
            job_version_id=job_snapshot[0],
            job_revision=job_snapshot[1],
        )

    def register_document(self, owner_id: str, document_id: str) -> int:
        self._document_owners.setdefault(document_id, owner_id)
        return self.document_versions.setdefault(document_id, 0)

    def invalidate_document(self, owner_id: str, document_id: str) -> int:
        if self._document_owners.get(document_id, owner_id) != owner_id:
            return self.document_revision(owner_id, document_id)
        self.document_versions[document_id] = (
            self.document_versions.get(document_id, 0) + 1
        )
        for key in list(self.analyses):
            if key[0] == owner_id and document_id in key[1:]:
                del self.analyses[key]
                self.analysis_versions.pop(key, None)
        return self.document_versions[document_id]

    def document_revision(self, owner_id: str, document_id: str) -> int:
        if self._document_owners.get(document_id, owner_id) != owner_id:
            return 0
        return self.document_versions.get(document_id, 0)

    def clear(self) -> None:
        self.analyses.clear()
        self.document_versions.clear()
        self.analysis_versions.clear()
        self._document_owners.clear()


class PostgreSQLAnalysisState:
    """Transactional analysis persistence shared by all API workers."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def save(
        self,
        owner_id: str,
        resume_id: str,
        job_id: str,
        payload: Mapping[str, Any],
        resume_snapshot: tuple[str, int],
        job_snapshot: tuple[str, int],
    ) -> StoredAnalysis:
        import json

        with self.engine.begin() as connection:
            # Serialize against invalidation and reject stale snapshots.  The
            # revision counters are row-locked in a stable order, so a document
            # replacement/delete committed by another worker cannot be
            # overwritten by an analysis that read the documents earlier.
            self._assert_current(
                connection,
                owner_id,
                resume_id,
                resume_snapshot[1],
                job_id,
                job_snapshot[1],
            )
            row = (
                connection.execute(
                    text(
                        """
                        INSERT INTO analyses
                            (id, owner_id, resume_id, job_id, payload,
                             resume_version_id, resume_revision,
                             job_version_id, job_revision)
                        VALUES
                            (:id, :owner_id, :resume_id, :job_id,
                             CAST(:payload AS jsonb), :resume_version_id,
                             :resume_revision, :job_version_id, :job_revision)
                        ON CONFLICT (owner_id, resume_id, job_id) DO UPDATE
                        SET payload = EXCLUDED.payload,
                            resume_version_id = EXCLUDED.resume_version_id,
                            resume_revision = EXCLUDED.resume_revision,
                            job_version_id = EXCLUDED.job_version_id,
                            job_revision = EXCLUDED.job_revision,
                            revision = analyses.revision + 1,
                            updated_at = now()
                        RETURNING revision
                        """
                    ),
                    {
                        "id": str(uuid4()),
                        "owner_id": owner_id,
                        "resume_id": resume_id,
                        "job_id": job_id,
                        "payload": json.dumps(dict(payload)),
                        "resume_version_id": resume_snapshot[0],
                        "resume_revision": resume_snapshot[1],
                        "job_version_id": job_snapshot[0],
                        "job_revision": job_snapshot[1],
                    },
                )
                .mappings()
                .one()
            )
        return StoredAnalysis(
            owner_id=owner_id,
            resume_id=resume_id,
            job_id=job_id,
            payload=dict(payload),
            revision=int(row["revision"]),
            resume_version_id=resume_snapshot[0],
            resume_revision=resume_snapshot[1],
            job_version_id=job_snapshot[0],
            job_revision=job_snapshot[1],
        )

    def get(self, owner_id: str, resume_id: str, job_id: str) -> StoredAnalysis | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        """
                        SELECT owner_id, resume_id, job_id, payload, revision,
                               resume_version_id, resume_revision,
                               job_version_id, job_revision
                        FROM analyses
                        WHERE owner_id = :owner_id
                          AND resume_id = :resume_id
                          AND job_id = :job_id
                        """
                    ),
                    {
                        "owner_id": owner_id,
                        "resume_id": resume_id,
                        "job_id": job_id,
                    },
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return StoredAnalysis(
            owner_id=row["owner_id"],
            resume_id=row["resume_id"],
            job_id=row["job_id"],
            payload=dict(row["payload"]),
            revision=int(row["revision"]),
            resume_version_id=row["resume_version_id"],
            resume_revision=int(row["resume_revision"]),
            job_version_id=row["job_version_id"],
            job_revision=int(row["job_revision"]),
        )

    def register_document(self, owner_id: str, document_id: str) -> int:
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO document_revisions (document_id, owner_id, revision)
                    SELECT :document_id, :owner_id, 0
                    WHERE EXISTS (
                        SELECT 1 FROM documents
                        WHERE id = :document_id AND owner_id = :owner_id
                    )
                    ON CONFLICT (document_id) DO NOTHING
                    """
                ),
                {"document_id": document_id, "owner_id": owner_id},
            )
        return self.document_revision(owner_id, document_id)

    def invalidate_document(self, owner_id: str, document_id: str) -> int:
        with self.engine.begin() as connection:
            revision = self._bump(connection, owner_id, document_id)
            connection.execute(
                text(
                    """
                    DELETE FROM analyses
                    WHERE owner_id = :owner_id
                      AND (resume_id = :document_id OR job_id = :document_id)
                    """
                ),
                {"owner_id": owner_id, "document_id": document_id},
            )
        return revision

    def document_revision(self, owner_id: str, document_id: str) -> int:
        with self.engine.connect() as connection:
            value = connection.execute(
                text(
                    """
                    SELECT revision FROM document_revisions
                    WHERE document_id = :document_id AND owner_id = :owner_id
                    """
                ),
                {"document_id": document_id, "owner_id": owner_id},
            ).scalar_one_or_none()
        return int(value) if value is not None else 0

    def bump_document_revision(self, owner_id: str, document_id: str) -> int:
        with self.engine.begin() as connection:
            return self._bump(connection, owner_id, document_id)

    @staticmethod
    def _assert_current(
        connection: Any,
        owner_id: str,
        resume_id: str,
        resume_revision: int,
        job_id: str,
        job_revision: int,
    ) -> None:
        if resume_id == job_id:
            raise AnalysisStateConflict(
                "An analysis requires two distinct documents."
            )
        rows = connection.execute(
            text(
                """
                SELECT document_id, revision
                FROM document_revisions
                WHERE owner_id = :owner_id
                  AND document_id IN (:resume_id, :job_id)
                ORDER BY document_id
                FOR UPDATE
                """
            ),
            {
                "owner_id": owner_id,
                "resume_id": resume_id,
                "job_id": job_id,
            },
        ).mappings()
        observed = {row["document_id"]: int(row["revision"]) for row in rows}
        expected = {resume_id: resume_revision, job_id: job_revision}
        if observed != expected:
            raise AnalysisStateConflict(
                "The documents changed before the analysis could be stored."
            )
        active = connection.execute(
            text(
                """
                SELECT count(*)
                FROM documents
                WHERE owner_id = :owner_id
                  AND id IN (:resume_id, :job_id)
                  AND status = 'active'
                """
            ),
            {
                "owner_id": owner_id,
                "resume_id": resume_id,
                "job_id": job_id,
            },
        ).scalar_one()
        if int(active) != len(expected):
            raise AnalysisStateConflict(
                "The documents changed before the analysis could be stored."
            )

    @staticmethod
    def _bump(connection: Any, owner_id: str, document_id: str) -> int:
        value = connection.execute(
            text(
                """
                INSERT INTO document_revisions (document_id, owner_id, revision)
                SELECT :document_id, :owner_id, 1
                WHERE EXISTS (
                    SELECT 1 FROM documents
                    WHERE id = :document_id AND owner_id = :owner_id
                )
                ON CONFLICT (document_id) DO UPDATE
                SET revision = document_revisions.revision + 1,
                    updated_at = now()
                WHERE document_revisions.owner_id = EXCLUDED.owner_id
                RETURNING revision
                """
            ),
            {"document_id": document_id, "owner_id": owner_id},
        ).scalar_one_or_none()
        return int(value) if value is not None else 0

    def clear(self) -> None:
        # Never delete durable data on shutdown.
        return None
