from typing import Protocol

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine, RowMapping
from uuid import uuid4

from .config import Settings
from .database import create_database_engine
from .models import Chunk, Document, DocumentType
from .persistence import INSERT_CHUNK_SQL, chunk_insert_params
from .store import ChunkStore, bm25_rank


class DocumentCatalog(Protocol):
    """Owner-scoped document, chunk and lexical retrieval access used by the API."""

    def close(self) -> None: ...

    def check_ready(self) -> bool: ...

    def save_document(self, document: Document, content_fingerprint: str) -> None: ...

    def get_document(self, owner_id: str, document_id: str) -> Document | None: ...

    def get_document_version(self, owner_id: str, document_id: str) -> str | None: ...

    def list_documents(self, owner_id: str) -> list[Document]: ...

    def delete_document(self, owner_id: str, document_id: str) -> bool: ...

    def search(
        self,
        query: str,
        *,
        owner_id: str,
        top_k: int = 5,
        document_type: DocumentType | None = None,
        document_id: str | None = None,
    ) -> list[Chunk]: ...


def _validate_ownership(document: Document) -> None:
    for chunk in document.chunks:
        if chunk.owner_id != document.owner_id or chunk.document_id != document.id:
            raise ValueError("Chunk ownership or document mismatch")


class InMemoryDocumentCatalog:
    def __init__(self) -> None:
        self._documents: dict[str, Document] = {}
        self._document_versions: dict[str, str] = {}
        self._chunks = ChunkStore()

    def close(self) -> None:
        self._documents.clear()
        self._document_versions.clear()
        self._chunks = ChunkStore()

    def check_ready(self) -> bool:
        return True

    def save_document(self, document: Document, content_fingerprint: str) -> None:
        _validate_ownership(document)
        self._documents[document.id] = document
        self._document_versions[document.id] = str(uuid4())
        self._chunks.add(document.chunks)

    def get_document(self, owner_id: str, document_id: str) -> Document | None:
        document = self._documents.get(document_id)
        return document if document and document.owner_id == owner_id else None

    def get_document_version(self, owner_id: str, document_id: str) -> str | None:
        if self.get_document(owner_id, document_id) is None:
            return None
        return self._document_versions[document_id]

    def list_documents(self, owner_id: str) -> list[Document]:
        return sorted(
            (d for d in self._documents.values() if d.owner_id == owner_id),
            key=lambda d: d.created_at,
        )

    def delete_document(self, owner_id: str, document_id: str) -> bool:
        if self.get_document(owner_id, document_id) is None:
            return False
        del self._documents[document_id]
        del self._document_versions[document_id]
        self._chunks.delete_document(document_id, owner_id)
        return True

    def search(
        self,
        query: str,
        *,
        owner_id: str,
        top_k: int = 5,
        document_type: DocumentType | None = None,
        document_id: str | None = None,
    ) -> list[Chunk]:
        return self._chunks.search(
            query,
            top_k=top_k,
            document_type=document_type,
            owner_id=owner_id,
            document_id=document_id,
        )


_CHUNK_COLUMNS = """
    c.external_chunk_id, c.document_id, d.owner_id, d.document_type,
    c.extracted_text, c.chunk_index, c.chunker_version, c.counting_strategy,
    c.estimated_token_count, c.page_number, c.section, c.section_type,
    c.filename, c.source_block_type, c.table_id, c.table_row_index,
    c.table_header, c.source_start_offset, c.source_end_offset
"""


def _chunk_from_row(row: RowMapping) -> Chunk:
    return Chunk(
        id=row["external_chunk_id"],
        document_id=row["document_id"],
        owner_id=row["owner_id"],
        document_type=DocumentType(row["document_type"]),
        text=row["extracted_text"],
        chunk_sequence=row["chunk_index"] + 1,
        chunker_version=row["chunker_version"],
        counting_strategy=row["counting_strategy"],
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
        start_offset=row["source_start_offset"],
        end_offset=row["source_end_offset"],
    )


def build_document_catalog(settings: Settings) -> DocumentCatalog:
    if settings.document_store == "postgres":
        if (
            settings.database_url is None
            or not settings.database_url.get_secret_value().strip()
        ):
            raise ValueError("DATABASE_URL is required when DOCUMENT_STORE=postgres.")
        return PostgreSQLDocumentCatalog(create_database_engine(settings.database_url))
    return InMemoryDocumentCatalog()


class PostgreSQLDocumentCatalog:
    """Durable catalog; only the current version of each document is readable."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def close(self) -> None:
        self.engine.dispose()

    def check_ready(self) -> bool:
        with self.engine.connect() as connection:
            return connection.execute(text("SELECT 1")).scalar_one() == 1

    def save_document(self, document: Document, content_fingerprint: str) -> None:
        _validate_ownership(document)
        version_id = str(uuid4())
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO documents
                        (id, owner_id, filename, document_type, content_type, status, created_at)
                    VALUES
                        (:id, :owner_id, :filename, :document_type, :content_type,
                         'active', :created_at)
                    """
                ),
                {
                    "id": document.id,
                    "owner_id": document.owner_id,
                    "filename": document.filename,
                    "document_type": document.document_type.value,
                    "content_type": document.content_type,
                    "created_at": document.created_at,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO document_versions
                        (id, document_id, version_number, content_fingerprint, is_current)
                    VALUES (:id, :document_id, 1, :content_fingerprint, TRUE)
                    """
                ),
                {
                    "id": version_id,
                    "document_id": document.id,
                    "content_fingerprint": content_fingerprint,
                },
            )
            if document.chunks:
                connection.execute(
                    INSERT_CHUNK_SQL,
                    [
                        chunk_insert_params(version_id, chunk)
                        for chunk in document.chunks
                    ],
                )

    def get_document(self, owner_id: str, document_id: str) -> Document | None:
        with self.engine.connect() as connection:
            documents = self._load(connection, owner_id, document_id)
        return documents[0] if documents else None

    def get_document_version(self, owner_id: str, document_id: str) -> str | None:
        with self.engine.connect() as connection:
            return connection.execute(
                text(
                    """
                    SELECT dv.id
                    FROM document_versions dv
                    JOIN documents d ON d.id = dv.document_id
                    WHERE d.owner_id = :owner_id
                      AND d.id = :document_id
                      AND d.status = 'active'
                      AND dv.is_current = TRUE
                    """
                ),
                {"owner_id": owner_id, "document_id": document_id},
            ).scalar_one_or_none()

    def list_documents(self, owner_id: str) -> list[Document]:
        with self.engine.connect() as connection:
            return self._load(connection, owner_id, None)

    def delete_document(self, owner_id: str, document_id: str) -> bool:
        with self.engine.begin() as connection:
            result = connection.execute(
                text("DELETE FROM documents WHERE id = :id AND owner_id = :owner_id"),
                {"id": document_id, "owner_id": owner_id},
            )
        return bool(result.rowcount)

    def search(
        self,
        query: str,
        *,
        owner_id: str,
        top_k: int = 5,
        document_type: DocumentType | None = None,
        document_id: str | None = None,
    ) -> list[Chunk]:
        with self.engine.connect() as connection:
            candidates = self._load_chunks(
                connection, owner_id, document_id, document_type
            )
        return bm25_rank(query, candidates, top_k)

    def _load(
        self, connection: Connection, owner_id: str, document_id: str | None
    ) -> list[Document]:
        rows = connection.execute(
            text(
                """
                SELECT id, owner_id, filename, document_type, content_type, created_at
                FROM documents
                WHERE owner_id = :owner_id AND status = 'active'
                  AND (CAST(:document_id AS text) IS NULL OR id = :document_id)
                ORDER BY created_at, id
                """
            ),
            {"owner_id": owner_id, "document_id": document_id},
        ).mappings()
        chunks_by_document: dict[str, list[Chunk]] = {}
        for chunk in self._load_chunks(connection, owner_id, document_id, None):
            chunks_by_document.setdefault(chunk.document_id, []).append(chunk)
        return [
            Document(
                id=row["id"],
                owner_id=row["owner_id"],
                filename=row["filename"],
                document_type=DocumentType(row["document_type"]),
                content_type=row["content_type"],
                created_at=row["created_at"],
                chunks=chunks_by_document.get(row["id"], []),
            )
            for row in rows
        ]

    @staticmethod
    def _load_chunks(
        connection: Connection,
        owner_id: str,
        document_id: str | None,
        document_type: DocumentType | None,
    ) -> list[Chunk]:
        rows = connection.execute(
            text(
                f"""
                SELECT {_CHUNK_COLUMNS}
                FROM documents d
                JOIN document_versions dv ON dv.document_id = d.id AND dv.is_current
                JOIN document_chunks c ON c.document_version_id = dv.id
                WHERE d.owner_id = :owner_id AND d.status = 'active'
                  AND (CAST(:document_id AS text) IS NULL OR d.id = :document_id)
                  AND (CAST(:document_type AS text) IS NULL
                       OR d.document_type = :document_type)
                ORDER BY d.created_at, d.id, c.chunk_index
                """
            ),
            {
                "owner_id": owner_id,
                "document_id": document_id,
                "document_type": document_type.value if document_type else None,
            },
        ).mappings()
        return [_chunk_from_row(row) for row in rows]
