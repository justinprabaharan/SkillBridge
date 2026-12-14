from __future__ import annotations

from _thread import LockType
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import logging
import sys
from threading import Lock
from typing import ContextManager, Iterator, Literal, Protocol
from uuid import uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from pgvector.sqlalchemy import Vector  # type: ignore[import-untyped]

from .embedding_service import (
    EmbeddedChunk,
    EmbeddingInputError,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
)
from .models import Chunk, DocumentType, IndexingStatus

logger = logging.getLogger(__name__)

_RETRYABLE_OPERATION_FAILURES = frozenset(
    {"embedding generation failed", "embedding persistence failed"}
)


@dataclass(frozen=True)
class DocumentRecord:
    id: str
    owner_id: str
    filename: str
    document_type: DocumentType
    content_type: str
    status: str


@dataclass(frozen=True)
class DocumentVersionRecord:
    id: str
    document_id: str
    version_number: int
    content_fingerprint: str
    is_current: bool


@dataclass(frozen=True)
class ChunkRecord:
    id: str
    external_chunk_id: str
    document_id: str
    document_version_id: str
    chunk_index: int
    text: str
    estimated_token_count: int
    page_number: int | None
    section: str | None
    section_type: str | None
    filename: str | None
    source_block_type: str | None
    table_id: str | None
    table_row_index: int | None
    table_header: str | None
    source_start_offset: int
    source_end_offset: int | None
    chunker_version: str
    counting_strategy: str


@dataclass(frozen=True)
class EmbeddingRecord:
    id: str
    chunk_id: str
    document_version_id: str
    model_id: str
    dimensions: int
    vector: tuple[float, ...]
    preprocessing_version: str
    input_tokens: int


@dataclass(frozen=True)
class EmbeddingOperationRecord:
    id: str
    document_version_id: str
    model_id: str
    preprocessing_version: str
    status: Literal["running", "succeeded", "failed"]
    expected_chunk_count: int
    persisted_chunk_count: int
    failure_status: str | None = None


class EmbeddingOperationInProgressError(RuntimeError):
    """An equivalent embedding operation already holds the indexing scope."""


class DocumentRepository(Protocol):
    def ensure_document(
        self,
        owner_id: str,
        document_id: str,
        filename: str,
        document_type: DocumentType,
        content_type: str,
    ) -> DocumentRecord: ...

    def ensure_version(
        self,
        owner_id: str,
        document_id: str,
        content_fingerprint: str,
    ) -> tuple[DocumentVersionRecord, bool]: ...

    def get_version(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> DocumentVersionRecord: ...


class ChunkRepository(Protocol):
    def get_chunks(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> tuple[ChunkRecord, ...]: ...

    def upsert_chunks(
        self,
        owner_id: str,
        document_version_id: str,
        chunks: Sequence[Chunk],
    ) -> tuple[ChunkRecord, ...]: ...

    def compatible_chunk_ids(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> frozenset[str]: ...


class EmbeddingRepository(Protocol):
    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int: ...


class EmbeddingOperationRepository(Protocol):
    def indexing_lock(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> ContextManager[bool]: ...

    def start(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
        expected_chunk_count: int,
    ) -> EmbeddingOperationRecord: ...

    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None: ...

    def latest_operation(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> EmbeddingOperationRecord | None: ...


class EmbeddingPersistenceRepository(
    DocumentRepository,
    ChunkRepository,
    EmbeddingRepository,
    EmbeddingOperationRepository,
    Protocol,
):
    pass


def content_fingerprint(content: bytes) -> str:
    return sha256(content).hexdigest()


def _indexing_lock_key(
    owner_id: str,
    document_version_id: str,
    model_id: str,
    preprocessing_version: str,
) -> int:
    scope = "\0".join(
        (owner_id, document_version_id, model_id, preprocessing_version)
    )
    return int.from_bytes(
        sha256(scope.encode("utf-8")).digest()[:8],
        "big",
        signed=True,
    )


INSERT_CHUNK_SQL = text(
    """
    INSERT INTO document_chunks
        (id, external_chunk_id, document_id, document_version_id,
         chunk_index, extracted_text, estimated_token_count,
         page_number, section, section_type, filename,
         source_block_type, table_id, table_row_index, table_header,
         source_start_offset, source_end_offset,
         chunker_version, counting_strategy)
    VALUES
        (:id, :external_chunk_id, :document_id, :document_version_id,
         :chunk_index, :extracted_text, :estimated_token_count,
         :page_number, :section, :section_type, :filename,
         :source_block_type, :table_id, :table_row_index, :table_header,
         :source_start_offset, :source_end_offset,
         :chunker_version, :counting_strategy)
    ON CONFLICT (document_version_id, external_chunk_id) DO NOTHING
    """
)


def chunk_insert_params(document_version_id: str, chunk: Chunk) -> dict[str, object]:
    return {
        "id": f"{document_version_id}:{chunk.id}",
        "external_chunk_id": chunk.id,
        "document_id": chunk.document_id,
        "document_version_id": document_version_id,
        "chunk_index": chunk.chunk_sequence - 1,
        "extracted_text": chunk.text,
        "estimated_token_count": chunk.estimated_token_count,
        "page_number": chunk.page_number,
        "section": chunk.section,
        "section_type": chunk.section_type,
        "filename": chunk.filename,
        "source_block_type": chunk.source_block_type,
        "table_id": chunk.table_id,
        "table_row_index": chunk.table_row_index,
        "table_header": chunk.table_header,
        "source_start_offset": chunk.source_start_offset,
        "source_end_offset": chunk.source_end_offset,
        "chunker_version": chunk.chunker_version,
        "counting_strategy": chunk.counting_strategy,
    }


class InMemoryPersistenceRepository:
    def __init__(self) -> None:
        self.documents: dict[str, DocumentRecord] = {}
        self.versions: dict[str, DocumentVersionRecord] = {}
        self.chunks: dict[str, ChunkRecord] = {}
        self.embeddings: dict[str, EmbeddingRecord] = {}
        self.operations: dict[str, EmbeddingOperationRecord] = {}
        self._operation_locks: dict[tuple[str, str, str, str], LockType] = {}
        self._operation_locks_guard = Lock()

    @contextmanager
    def indexing_lock(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> Iterator[bool]:
        scope = (owner_id, document_version_id, model_id, preprocessing_version)
        with self._operation_locks_guard:
            lock = self._operation_locks.setdefault(scope, Lock())
        acquired = lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()

    def ensure_document(
        self,
        owner_id: str,
        document_id: str,
        filename: str,
        document_type: DocumentType,
        content_type: str,
    ) -> DocumentRecord:
        existing = self.documents.get(document_id)
        if existing is not None:
            if existing.owner_id != owner_id:
                raise KeyError("Document not found")
            return existing
        record = DocumentRecord(
            id=document_id,
            owner_id=owner_id,
            filename=filename,
            document_type=document_type,
            content_type=content_type,
            status="active",
        )
        self.documents[document_id] = record
        return record

    def ensure_version(
        self,
        owner_id: str,
        document_id: str,
        content_fingerprint: str,
    ) -> tuple[DocumentVersionRecord, bool]:
        document = self.documents.get(document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document not found")
        for existing in self.versions.values():
            if (
                existing.document_id == document_id
                and existing.content_fingerprint == content_fingerprint
            ):
                return existing, False
        existing_for_document = [
            item for item in self.versions.values() if item.document_id == document_id
        ]
        for item in existing_for_document:
            self.versions[item.id] = DocumentVersionRecord(
                id=item.id,
                document_id=item.document_id,
                version_number=item.version_number,
                content_fingerprint=item.content_fingerprint,
                is_current=False,
            )
        record = DocumentVersionRecord(
            id=str(uuid4()),
            document_id=document_id,
            version_number=len(existing_for_document) + 1,
            content_fingerprint=content_fingerprint,
            is_current=True,
        )
        self.versions[record.id] = record
        return record, True

    def get_version(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> DocumentVersionRecord:
        version = self.versions.get(document_version_id)
        if version is None:
            raise KeyError("Document version not found")
        document = self.documents.get(version.document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document version not found")
        return version

    def get_chunks(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> tuple[ChunkRecord, ...]:
        version = self.versions.get(document_version_id)
        if version is None:
            raise KeyError("Document version not found")
        document = self.documents.get(version.document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document version not found")
        return tuple(
            sorted(
                (
                    chunk
                    for chunk in self.chunks.values()
                    if chunk.document_version_id == document_version_id
                ),
                key=lambda chunk: chunk.chunk_index,
            )
        )

    def upsert_chunks(
        self,
        owner_id: str,
        document_version_id: str,
        chunks: Sequence[Chunk],
    ) -> tuple[ChunkRecord, ...]:
        version = self.versions.get(document_version_id)
        if version is None:
            raise KeyError("Document version not found")
        document = self.documents.get(version.document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document not found")
        records: list[ChunkRecord] = []
        for chunk in chunks:
            if chunk.owner_id != owner_id or chunk.document_id != version.document_id:
                raise ValueError("Chunk ownership or document mismatch")
            record_id = f"{document_version_id}:{chunk.id}"
            record = ChunkRecord(
                id=record_id,
                external_chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_version_id=document_version_id,
                chunk_index=chunk.chunk_sequence - 1,
                text=chunk.text,
                estimated_token_count=chunk.estimated_token_count,
                page_number=chunk.page_number,
                section=chunk.section,
                section_type=chunk.section_type,
                filename=chunk.filename,
                source_block_type=chunk.source_block_type,
                table_id=chunk.table_id,
                table_row_index=chunk.table_row_index,
                table_header=chunk.table_header,
                source_start_offset=chunk.source_start_offset,
                source_end_offset=chunk.source_end_offset,
                chunker_version=chunk.chunker_version,
                counting_strategy=chunk.counting_strategy,
            )
            self.chunks[record_id] = record
            records.append(record)
        return tuple(records)

    def compatible_chunk_ids(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> frozenset[str]:
        version = self.versions.get(document_version_id)
        if version is None:
            raise KeyError("Document version not found")
        document = self.documents.get(version.document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document not found")
        return frozenset(
            embedding.chunk_id
            for embedding in self.embeddings.values()
            if embedding.document_version_id == document_version_id
            and embedding.model_id == model_id
            and embedding.preprocessing_version == preprocessing_version
        )

    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int:
        version = self.versions.get(document_version_id)
        if version is None:
            raise KeyError("Document version not found")
        document = self.documents.get(version.document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document not found")
        for embedded in embeddings:
            if embedded.dimensions != 1024 or len(embedded.embedding) != 1024:
                raise ValueError("Embedding dimensions must be 1024")
        persisted = 0
        for embedded in embeddings:
            chunk_record_id = f"{document_version_id}:{embedded.chunk_id}"
            chunk = self.chunks.get(chunk_record_id)
            if chunk is None:
                raise KeyError("Chunk not found")
            key = (chunk_record_id, embedded.model_id, embedded.preprocessing_version)
            if any(
                item.chunk_id == key[0]
                and item.model_id == key[1]
                and item.preprocessing_version == key[2]
                for item in self.embeddings.values()
            ):
                continue
            if embedded.dimensions != 1024 or len(embedded.embedding) != 1024:
                raise ValueError("Embedding dimensions must be 1024")
            record = EmbeddingRecord(
                id=str(uuid4()),
                chunk_id=chunk_record_id,
                document_version_id=document_version_id,
                model_id=embedded.model_id,
                dimensions=embedded.dimensions,
                vector=embedded.embedding,
                preprocessing_version=embedded.preprocessing_version,
                input_tokens=embedded.input_tokens,
            )
            self.embeddings[record.id] = record
            persisted += 1
        return persisted

    def start(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
        expected_chunk_count: int,
    ) -> EmbeddingOperationRecord:
        version = self.versions.get(document_version_id)
        if version is None:
            raise KeyError("Document version not found")
        document = self.documents.get(version.document_id)
        if document is None or document.owner_id != owner_id:
            raise KeyError("Document not found")
        for operation in tuple(self.operations.values()):
            if (
                operation.document_version_id == document_version_id
                and operation.model_id == model_id
                and operation.preprocessing_version == preprocessing_version
                and operation.status == "running"
            ):
                self.operations[operation.id] = EmbeddingOperationRecord(
                    id=operation.id,
                    document_version_id=operation.document_version_id,
                    model_id=operation.model_id,
                    preprocessing_version=operation.preprocessing_version,
                    status="failed",
                    expected_chunk_count=operation.expected_chunk_count,
                    persisted_chunk_count=operation.persisted_chunk_count,
                    failure_status="embedding operation interrupted",
                )
        record = EmbeddingOperationRecord(
            id=str(uuid4()),
            document_version_id=document_version_id,
            model_id=model_id,
            preprocessing_version=preprocessing_version,
            status="running",
            expected_chunk_count=expected_chunk_count,
            persisted_chunk_count=0,
        )
        self.operations[record.id] = record
        return record

    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None:
        record = self.operations.get(operation_id)
        if record is None:
            raise KeyError("Embedding operation not found")
        version = self.versions.get(record.document_version_id)
        document = self.documents.get(version.document_id) if version else None
        if document is None or document.owner_id != owner_id:
            raise KeyError("Embedding operation not found")
        self.operations[operation_id] = EmbeddingOperationRecord(
            id=record.id,
            document_version_id=record.document_version_id,
            model_id=record.model_id,
            preprocessing_version=record.preprocessing_version,
            status=status,
            expected_chunk_count=record.expected_chunk_count,
            persisted_chunk_count=persisted_chunk_count,
            failure_status=failure,
        )

    def latest_operation(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> EmbeddingOperationRecord | None:
        self.get_version(owner_id, document_version_id)
        latest: EmbeddingOperationRecord | None = None
        for operation in self.operations.values():
            if (
                operation.document_version_id == document_version_id
                and operation.model_id == model_id
                and operation.preprocessing_version == preprocessing_version
            ):
                latest = operation
        return latest


class PostgreSQLPersistenceRepository(InMemoryPersistenceRepository):
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    def ensure_document(
        self,
        owner_id: str,
        document_id: str,
        filename: str,
        document_type: DocumentType,
        content_type: str,
    ) -> DocumentRecord:
        with self.session_factory() as session:
            session.execute(
                text(
                    """
                    INSERT INTO documents (id, owner_id, filename, document_type, content_type, status)
                    VALUES (:id, :owner_id, :filename, :document_type, :content_type, 'active')
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "id": document_id,
                    "owner_id": owner_id,
                    "filename": filename,
                    "document_type": document_type.value,
                    "content_type": content_type,
                },
            )
            row = (
                session.execute(
                    text(
                        """
                    SELECT id, owner_id, filename, document_type, content_type, status
                    FROM documents
                    WHERE id = :id AND owner_id = :owner_id
                    """
                    ),
                    {"id": document_id, "owner_id": owner_id},
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise KeyError("Document not found")
            session.commit()
            return DocumentRecord(
                id=row["id"],
                owner_id=row["owner_id"],
                filename=row["filename"],
                document_type=DocumentType(row["document_type"]),
                content_type=row["content_type"],
                status=row["status"],
            )

    def ensure_version(
        self,
        owner_id: str,
        document_id: str,
        content_fingerprint: str,
    ) -> tuple[DocumentVersionRecord, bool]:
        with self.session_factory() as session:
            document = session.execute(
                text(
                    """
                    SELECT id
                    FROM documents
                    WHERE id = :id AND owner_id = :owner_id
                    FOR UPDATE
                    """
                ),
                {"id": document_id, "owner_id": owner_id},
            ).first()
            if document is None:
                raise KeyError("Document not found")
            duplicate = (
                session.execute(
                    text(
                        """
                    SELECT id, document_id, version_number, content_fingerprint, is_current
                    FROM document_versions
                    WHERE document_id = :document_id
                      AND content_fingerprint = :content_fingerprint
                    """
                    ),
                    {
                        "document_id": document_id,
                        "content_fingerprint": content_fingerprint,
                    },
                )
                .mappings()
                .one_or_none()
            )
            if duplicate is not None:
                session.commit()
                return DocumentVersionRecord(
                    id=duplicate["id"],
                    document_id=duplicate["document_id"],
                    version_number=duplicate["version_number"],
                    content_fingerprint=duplicate["content_fingerprint"],
                    is_current=duplicate["is_current"],
                ), False
            session.execute(
                text(
                    """
                    UPDATE document_versions
                    SET is_current = FALSE
                    WHERE document_id = :document_id AND is_current = TRUE
                    """
                ),
                {"document_id": document_id},
            )
            maximum = session.execute(
                text(
                    "SELECT COALESCE(MAX(version_number), 0) FROM document_versions "
                    "WHERE document_id = :document_id"
                ),
                {"document_id": document_id},
            ).scalar_one()
            version_id = str(uuid4())
            session.execute(
                text(
                    """
                    INSERT INTO document_versions
                        (id, document_id, version_number, content_fingerprint, is_current)
                    VALUES
                        (:id, :document_id, :version_number, :content_fingerprint, TRUE)
                    """
                ),
                {
                    "id": version_id,
                    "document_id": document_id,
                    "version_number": int(maximum) + 1,
                    "content_fingerprint": content_fingerprint,
                },
            )
            session.commit()
            return DocumentVersionRecord(
                id=version_id,
                document_id=document_id,
                version_number=int(maximum) + 1,
                content_fingerprint=content_fingerprint,
                is_current=True,
            ), True

    def get_version(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> DocumentVersionRecord:
        with self.session_factory() as session:
            row = (
                session.execute(
                    text(
                        """
                    SELECT dv.id, dv.document_id, dv.version_number,
                           dv.content_fingerprint, dv.is_current
                    FROM document_versions dv
                    JOIN documents d ON d.id = dv.document_id
                    WHERE dv.id = :version_id AND d.owner_id = :owner_id
                    """
                    ),
                    {"version_id": document_version_id, "owner_id": owner_id},
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise KeyError("Document version not found")
            return DocumentVersionRecord(
                id=row["id"],
                document_id=row["document_id"],
                version_number=row["version_number"],
                content_fingerprint=row["content_fingerprint"],
                is_current=row["is_current"],
            )

    def get_chunks(
        self,
        owner_id: str,
        document_version_id: str,
    ) -> tuple[ChunkRecord, ...]:
        with self.session_factory() as session:
            version = session.execute(
                text(
                    """
                    SELECT dv.id
                    FROM document_versions dv
                    JOIN documents d ON d.id = dv.document_id
                    WHERE dv.id = :version_id AND d.owner_id = :owner_id
                    """
                ),
                {"version_id": document_version_id, "owner_id": owner_id},
            ).first()
            if version is None:
                raise KeyError("Document version not found")
            rows = (
                session.execute(
                    text(
                        """
                        SELECT c.id, c.external_chunk_id, c.document_id,
                               c.document_version_id, c.chunk_index,
                               c.extracted_text, c.estimated_token_count,
                               c.page_number, c.section, c.section_type, c.filename,
                               c.source_block_type, c.table_id, c.table_row_index,
                               c.table_header, c.source_start_offset,
                               c.source_end_offset, c.chunker_version,
                               c.counting_strategy
                        FROM document_chunks c
                        JOIN document_versions dv ON dv.id = c.document_version_id
                        JOIN documents d ON d.id = dv.document_id
                        WHERE c.document_version_id = :version_id
                          AND d.owner_id = :owner_id
                        ORDER BY c.chunk_index
                        """
                    ),
                    {
                        "version_id": document_version_id,
                        "owner_id": owner_id,
                    },
                )
                .mappings()
                .all()
            )
            return tuple(
                ChunkRecord(
                    id=row["id"],
                    external_chunk_id=row["external_chunk_id"],
                    document_id=row["document_id"],
                    document_version_id=row["document_version_id"],
                    chunk_index=row["chunk_index"],
                    text=row["extracted_text"],
                    estimated_token_count=row["estimated_token_count"],
                    page_number=row["page_number"],
                    section=row["section"],
                    section_type=row["section_type"],
                    filename=row["filename"],
                    source_block_type=row["source_block_type"],
                    table_id=row["table_id"],
                    table_row_index=row["table_row_index"],
                    table_header=row["table_header"],
                    source_start_offset=row["source_start_offset"],
                    source_end_offset=row["source_end_offset"],
                    chunker_version=row["chunker_version"],
                    counting_strategy=row["counting_strategy"],
                )
                for row in rows
            )

    def upsert_chunks(
        self,
        owner_id: str,
        document_version_id: str,
        chunks: Sequence[Chunk],
    ) -> tuple[ChunkRecord, ...]:
        records: list[ChunkRecord] = []
        with self.session_factory() as session:
            version = (
                session.execute(
                    text(
                        """
                    SELECT dv.id, dv.document_id
                    FROM document_versions dv
                    JOIN documents d ON d.id = dv.document_id
                    WHERE dv.id = :version_id AND d.owner_id = :owner_id
                    """
                    ),
                    {"version_id": document_version_id, "owner_id": owner_id},
                )
                .mappings()
                .one_or_none()
            )
            if version is None:
                raise KeyError("Document version not found")
            for chunk in chunks:
                if (
                    chunk.owner_id != owner_id
                    or chunk.document_id != version["document_id"]
                ):
                    raise ValueError("Chunk ownership or document mismatch")
                record_id = f"{document_version_id}:{chunk.id}"
                session.execute(
                    INSERT_CHUNK_SQL, chunk_insert_params(document_version_id, chunk)
                )
                records.append(
                    ChunkRecord(
                        id=record_id,
                        external_chunk_id=chunk.id,
                        document_id=chunk.document_id,
                        document_version_id=document_version_id,
                        chunk_index=chunk.chunk_sequence - 1,
                        text=chunk.text,
                        estimated_token_count=chunk.estimated_token_count,
                        page_number=chunk.page_number,
                        section=chunk.section,
                        section_type=chunk.section_type,
                        filename=chunk.filename,
                        source_block_type=chunk.source_block_type,
                        table_id=chunk.table_id,
                        table_row_index=chunk.table_row_index,
                        table_header=chunk.table_header,
                        source_start_offset=chunk.source_start_offset,
                        source_end_offset=chunk.source_end_offset,
                        chunker_version=chunk.chunker_version,
                        counting_strategy=chunk.counting_strategy,
                    )
                )
            session.commit()
        return tuple(records)

    def compatible_chunk_ids(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> frozenset[str]:
        with self.session_factory() as session:
            rows = session.execute(
                text(
                    """
                    SELECT c.id
                    FROM embeddings e
                    JOIN document_chunks c ON c.id = e.chunk_id
                    JOIN document_versions dv ON dv.id = c.document_version_id
                    JOIN documents d ON d.id = dv.document_id
                    WHERE d.owner_id = :owner_id
                      AND c.document_version_id = :document_version_id
                      AND e.embedding_model_id = :model_id
                      AND e.preprocessing_version = :preprocessing_version
                    """
                ),
                {
                    "owner_id": owner_id,
                    "document_version_id": document_version_id,
                    "model_id": model_id,
                    "preprocessing_version": preprocessing_version,
                },
            ).scalars()
            return frozenset(rows)

    def persist_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> int:
        persisted = 0
        statement = text(
            """
            INSERT INTO embeddings
                (id, chunk_id, document_version_id, embedding_model_id,
                 embedding_dimensions, vector, preprocessing_version, input_tokens)
            SELECT
                :id, c.id, dv.id, :model_id, :dimensions,
                CAST(:vector AS vector(1024)), :preprocessing_version, :input_tokens
            FROM document_chunks c
            JOIN document_versions dv ON dv.id = c.document_version_id
            JOIN documents d ON d.id = dv.document_id
            WHERE c.id = :chunk_id
              AND dv.id = :document_version_id
              AND d.owner_id = :owner_id
            ON CONFLICT (chunk_id, embedding_model_id, preprocessing_version) DO NOTHING
            """
        ).bindparams(bindparam("vector", type_=Vector(1024)))
        with self.session_factory() as session:
            for embedded in embeddings:
                if embedded.dimensions != 1024 or len(embedded.embedding) != 1024:
                    raise ValueError("Embedding dimensions must be 1024")
                chunk_record_id = f"{document_version_id}:{embedded.chunk_id}"
                result = session.execute(
                    statement,
                    {
                        "id": str(uuid4()),
                        "chunk_id": chunk_record_id,
                        "document_version_id": document_version_id,
                        "owner_id": owner_id,
                        "model_id": embedded.model_id,
                        "dimensions": embedded.dimensions,
                        "vector": tuple(embedded.embedding),
                        "preprocessing_version": embedded.preprocessing_version,
                        "input_tokens": embedded.input_tokens,
                    },
                )
                persisted += getattr(result, "rowcount", 0)
            session.commit()
        return persisted

    @contextmanager
    def indexing_lock(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> Iterator[bool]:
        lock_key = _indexing_lock_key(
            owner_id,
            document_version_id,
            model_id,
            preprocessing_version,
        )
        with self.engine.connect() as connection:
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar_one()
            if not acquired:
                yield False
                return
            try:
                yield True
            finally:
                active_error = sys.exc_info()[1]
                try:
                    released = connection.execute(
                        text("SELECT pg_advisory_unlock(:lock_key)"),
                        {"lock_key": lock_key},
                    ).scalar_one()
                    if not released:
                        raise RuntimeError("Embedding indexing lock was not held.")
                except Exception as release_error:
                    try:
                        connection.invalidate()
                    except Exception as invalidate_error:
                        logger.error(
                            "Embedding lock connection invalidation failed",
                            extra={"error_type": type(invalidate_error).__name__},
                        )
                    if active_error is None:
                        raise
                    logger.error(
                        "Embedding indexing lock release failed",
                        extra={"error_type": type(release_error).__name__},
                    )

    def start(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
        expected_chunk_count: int,
    ) -> EmbeddingOperationRecord:
        operation_id = str(uuid4())
        with self.session_factory() as session:
            version = session.execute(
                text(
                    """
                    SELECT dv.id
                    FROM document_versions dv
                    JOIN documents d ON d.id = dv.document_id
                    WHERE dv.id = :version_id AND d.owner_id = :owner_id
                    """
                ),
                {"version_id": document_version_id, "owner_id": owner_id},
            ).first()
            if version is None:
                raise KeyError("Document version not found")
            session.execute(
                text(
                    """
                    UPDATE embedding_operations
                    SET status = 'failed',
                        failure_status = 'embedding operation interrupted',
                        completed_at = now()
                    WHERE document_version_id = :document_version_id
                      AND embedding_model_id = :model_id
                      AND preprocessing_version = :preprocessing_version
                      AND status = 'running'
                    """
                ),
                {
                    "document_version_id": document_version_id,
                    "model_id": model_id,
                    "preprocessing_version": preprocessing_version,
                },
            )
            session.execute(
                text(
                    """
                    INSERT INTO embedding_operations
                        (id, document_version_id, embedding_model_id,
                         preprocessing_version, status, expected_chunk_count,
                         persisted_chunk_count)
                    VALUES
                        (:id, :document_version_id, :model_id,
                         :preprocessing_version, 'running', :expected_chunk_count, 0)
                    """
                ),
                {
                    "id": operation_id,
                    "document_version_id": document_version_id,
                    "model_id": model_id,
                    "preprocessing_version": preprocessing_version,
                    "expected_chunk_count": expected_chunk_count,
                },
            )
            session.commit()
        return EmbeddingOperationRecord(
            id=operation_id,
            document_version_id=document_version_id,
            model_id=model_id,
            preprocessing_version=preprocessing_version,
            status="running",
            expected_chunk_count=expected_chunk_count,
            persisted_chunk_count=0,
        )

    def finish(
        self,
        owner_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> None:
        with self.session_factory() as session:
            result = session.execute(
                text(
                    """
                    UPDATE embedding_operations eo
                    SET status = :status,
                        persisted_chunk_count = :persisted_chunk_count,
                        failure_status = :failure_status,
                        completed_at = now()
                    FROM document_versions dv
                    JOIN documents d ON d.id = dv.document_id
                    WHERE eo.id = :operation_id
                      AND eo.document_version_id = dv.id
                      AND d.owner_id = :owner_id
                    """
                ),
                {
                    "operation_id": operation_id,
                    "owner_id": owner_id,
                    "status": status,
                    "persisted_chunk_count": persisted_chunk_count,
                    "failure_status": failure,
                },
            )
            if getattr(result, "rowcount", 0) != 1:
                raise KeyError("Embedding operation not found")
            session.commit()

    def latest_operation(
        self,
        owner_id: str,
        document_version_id: str,
        model_id: str,
        preprocessing_version: str,
    ) -> EmbeddingOperationRecord | None:
        with self.session_factory() as session:
            row = (
                session.execute(
                    text(
                        """
                        SELECT eo.id, eo.document_version_id,
                               eo.embedding_model_id, eo.preprocessing_version,
                               eo.status, eo.expected_chunk_count,
                               eo.persisted_chunk_count, eo.failure_status
                        FROM embedding_operations eo
                        JOIN document_versions dv ON dv.id = eo.document_version_id
                        JOIN documents d ON d.id = dv.document_id
                        WHERE d.owner_id = :owner_id
                          AND eo.document_version_id = :document_version_id
                          AND eo.embedding_model_id = :model_id
                          AND eo.preprocessing_version = :preprocessing_version
                        ORDER BY eo.started_at DESC, eo.id DESC
                        LIMIT 1
                        """
                    ),
                    {
                        "owner_id": owner_id,
                        "document_version_id": document_version_id,
                        "model_id": model_id,
                        "preprocessing_version": preprocessing_version,
                    },
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return EmbeddingOperationRecord(
            id=row["id"],
            document_version_id=row["document_version_id"],
            model_id=row["embedding_model_id"],
            preprocessing_version=row["preprocessing_version"],
            status=row["status"],
            expected_chunk_count=row["expected_chunk_count"],
            persisted_chunk_count=row["persisted_chunk_count"],
            failure_status=row["failure_status"],
        )


class EmbeddingPersistenceService:
    def __init__(
        self,
        orchestrator: EmbeddingOrchestrationService,
        repository: EmbeddingPersistenceRepository,
    ) -> None:
        self.orchestrator = orchestrator
        if orchestrator.dimensions != 1024:
            raise ValueError("Stage 3A requires 1024-dimensional embeddings.")
        self.repository = repository

    def persist_document(
        self,
        owner_id: str,
        document_id: str,
        filename: str,
        document_type: DocumentType,
        content_type: str,
        content: bytes,
        chunks: Sequence[Chunk],
    ) -> tuple[DocumentVersionRecord, bool, tuple[ChunkRecord, ...]]:
        self.repository.ensure_document(
            owner_id,
            document_id,
            filename,
            document_type,
            content_type,
        )
        fingerprint = content_fingerprint(content)
        version, created = self.repository.ensure_version(
            owner_id,
            document_id,
            fingerprint,
        )
        if not created:
            return (
                version,
                False,
                self.repository.get_chunks(owner_id, version.id),
            )
        persisted_chunks = self.repository.upsert_chunks(
            owner_id,
            version.id,
            chunks,
        )
        return version, True, persisted_chunks

    def process_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        chunks: Sequence[Chunk],
    ) -> EmbeddingOperationRecord:
        with self.repository.indexing_lock(
            owner_id,
            document_version_id,
            self.orchestrator.model_id,
            self.orchestrator.preprocessing_version,
        ) as acquired:
            if not acquired:
                raise EmbeddingOperationInProgressError(
                    "An equivalent embedding operation is already running "
                    "for this document version."
                )
            return self._process_locked(owner_id, document_version_id, chunks)

    def _process_locked(
        self,
        owner_id: str,
        document_version_id: str,
        chunks: Sequence[Chunk],
    ) -> EmbeddingOperationRecord:
        compatible = self.repository.compatible_chunk_ids(
            owner_id,
            document_version_id,
            self.orchestrator.model_id,
            self.orchestrator.preprocessing_version,
        )
        missing = tuple(
            chunk
            for chunk in chunks
            if f"{document_version_id}:{chunk.id}" not in compatible
        )
        operation = self.repository.start(
            owner_id,
            document_version_id,
            self.orchestrator.model_id,
            self.orchestrator.preprocessing_version,
            len(chunks),
        )
        try:
            if not missing:
                self.repository.finish(
                    owner_id,
                    operation.id,
                    "succeeded",
                    len(compatible),
                )
                return self._operation_record(
                    operation, "succeeded", len(compatible)
                )
            try:
                version = self.repository.get_version(owner_id, document_version_id)
                result = self.orchestrator.embed_chunks(
                    missing,
                    document_version=version.version_number,
                )
            except EmbeddingOperationError as exc:
                # Keep vectors the provider already returned before the failure.
                # A finalization failure must not hide the provider error.
                self._persist_partial_embeddings(
                    owner_id,
                    document_version_id,
                    exc.partial_embeddings,
                )
                raise
            self.repository.persist_embeddings(
                owner_id,
                document_version_id,
                result.embeddings,
            )
            compatible_after = self.repository.compatible_chunk_ids(
                owner_id,
                document_version_id,
                self.orchestrator.model_id,
                self.orchestrator.preprocessing_version,
            )
            total = len(compatible_after)
            status: Literal["succeeded", "failed"] = (
                "succeeded" if total == len(chunks) else "failed"
            )
            self.repository.finish(owner_id, operation.id, status, total)
            return self._operation_record(operation, status, total)
        except Exception as exc:
            remaining = self._compatible_count(owner_id, document_version_id)
            if remaining is not None and remaining == len(chunks):
                if self._finish_or_log(
                    owner_id,
                    document_version_id,
                    operation.id,
                    "succeeded",
                    remaining,
                ):
                    return self._operation_record(operation, "succeeded", remaining)
            else:
                self._finish_or_log(
                    owner_id,
                    document_version_id,
                    operation.id,
                    "failed",
                    remaining if remaining is not None else 0,
                    failure=self._failure_status(exc),
                )
            raise

    def _persist_partial_embeddings(
        self,
        owner_id: str,
        document_version_id: str,
        embeddings: Sequence[EmbeddedChunk],
    ) -> None:
        if not embeddings:
            return
        try:
            self.repository.persist_embeddings(
                owner_id,
                document_version_id,
                embeddings,
            )
        except Exception as exc:
            # The provider error that triggered partial persistence stays primary.
            logger.error(
                "Partial embedding persistence failed",
                extra={
                    "document_version_id": document_version_id,
                    "model_id": self.orchestrator.model_id,
                    "preprocessing_version": self.orchestrator.preprocessing_version,
                    "embedding_count": len(embeddings),
                    "error_type": type(exc).__name__,
                },
            )

    def _compatible_count(
        self, owner_id: str, document_version_id: str
    ) -> int | None:
        try:
            return len(
                self.repository.compatible_chunk_ids(
                    owner_id,
                    document_version_id,
                    self.orchestrator.model_id,
                    self.orchestrator.preprocessing_version,
                )
            )
        except Exception as exc:
            logger.error(
                "Embedding progress read failed during finalization",
                extra={
                    "document_version_id": document_version_id,
                    "model_id": self.orchestrator.model_id,
                    "preprocessing_version": self.orchestrator.preprocessing_version,
                    "error_type": type(exc).__name__,
                },
            )
            return None

    def _finish_or_log(
        self,
        owner_id: str,
        document_version_id: str,
        operation_id: str,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
        failure: str | None = None,
    ) -> bool:
        try:
            self.repository.finish(
                owner_id,
                operation_id,
                status,
                persisted_chunk_count,
                failure=failure,
            )
            return True
        except Exception as exc:
            logger.error(
                "Embedding operation finalization failed",
                extra={
                    "document_version_id": document_version_id,
                    "operation_id": operation_id,
                    "status": status,
                    "persisted_chunk_count": persisted_chunk_count,
                    "failure_status": failure,
                    "model_id": self.orchestrator.model_id,
                    "preprocessing_version": self.orchestrator.preprocessing_version,
                    "error_type": type(exc).__name__,
                },
            )
            return False

    @staticmethod
    def _failure_status(exc: Exception) -> str:
        if isinstance(exc, EmbeddingInputError):
            return "embedding input rejected"
        if isinstance(exc, EmbeddingOperationError):
            return "embedding generation failed"
        return "embedding persistence failed"

    @staticmethod
    def _operation_record(
        operation: EmbeddingOperationRecord,
        status: Literal["succeeded", "failed"],
        persisted_chunk_count: int,
    ) -> EmbeddingOperationRecord:
        return EmbeddingOperationRecord(
            id=operation.id,
            document_version_id=operation.document_version_id,
            model_id=operation.model_id,
            preprocessing_version=operation.preprocessing_version,
            status=status,
            expected_chunk_count=operation.expected_chunk_count,
            persisted_chunk_count=persisted_chunk_count,
        )

    def indexing_status(
        self, owner_id: str, document_version_id: str, expected_chunk_count: int
    ) -> IndexingStatus:
        compatible = self.repository.compatible_chunk_ids(
            owner_id,
            document_version_id,
            self.orchestrator.model_id,
            self.orchestrator.preprocessing_version,
        )
        indexed = min(len(compatible), expected_chunk_count)
        operation = self.repository.latest_operation(
            owner_id,
            document_version_id,
            self.orchestrator.model_id,
            self.orchestrator.preprocessing_version,
        )
        if indexed >= expected_chunk_count:
            status: Literal[
                "not_requested", "pending", "indexed", "partial", "failed"
            ] = "indexed"
            retryable = False
        elif operation is None or operation.status == "running":
            status = "pending"
            retryable = True
        elif indexed:
            status = "partial"
            retryable = operation.failure_status in _RETRYABLE_OPERATION_FAILURES
        else:
            status = "failed"
            retryable = operation.failure_status in _RETRYABLE_OPERATION_FAILURES
        return IndexingStatus(
            status=status,
            expected_chunks=expected_chunk_count,
            indexed_chunks=indexed,
            retryable=retryable,
        )
