import re
from collections import Counter

from .models import Chunk, DocumentType


class ChunkStore:
    """Replaceable retrieval store; keeps ownership and document type filters explicit."""

    def __init__(self) -> None:
        self._chunks: dict[str, Chunk] = {}

    def add(self, chunks: list[Chunk]) -> None:
        self._chunks.update({chunk.id: chunk for chunk in chunks})

    def delete_document(self, document_id: str, owner_id: str) -> None:
        self._chunks = {
            chunk_id: chunk
            for chunk_id, chunk in self._chunks.items()
            if chunk.document_id != document_id or chunk.owner_id != owner_id
        }

    def search(
        self,
        query: str,
        top_k: int = 5,
        document_type: DocumentType | None = None,
        *,
        owner_id: str,
        document_id: str | None = None,
    ) -> list[Chunk]:
        query_terms = set(re.findall(r"\b\w+\b", query.lower()))
        candidates = [
            chunk for chunk in self._chunks.values()
            if chunk.owner_id == owner_id
            and (document_type is None or chunk.document_type == document_type)
            and (document_id is None or chunk.document_id == document_id)
        ]
        ranked = sorted(
            candidates,
            key=lambda chunk: (
                len(query_terms & set(re.findall(r"\b\w+\b", chunk.text.lower()))),
                chunk.id,
            ),
            reverse=True,
        )
        return ranked[:top_k]


def extract_candidate_terms(text: str) -> set[str]:
    stop_words = {"and", "the", "with", "for", "from", "that", "this", "you", "are"}
    return {
        term for term in re.findall(r"\b[a-zA-Z][a-zA-Z0-9+#.-]{1,}\b", text.lower())
        if term not in stop_words
    }
