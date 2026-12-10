import re
from collections import Counter
from math import log

from .models import Chunk, DocumentType

_TOKEN = re.compile(r"[a-z0-9]+(?:[+#]+|(?:\.[a-z0-9]+)*)")
_QUERY_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "can", "could", "do", "does",
    "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on",
    "or", "the", "this", "to", "what", "which", "with", "would",
    "about", "align", "am", "assess", "best", "candidate", "compare", "describe",
    "evidence", "experience", "fit", "gap", "gaps", "have", "interview", "job",
    "match", "matching", "missing", "next", "position", "prepare", "preparation",
    "qualification", "qualifications", "relevant", "requirements", "resume", "review",
    "role", "should", "skill", "skills", "strengths", "strongest", "summarize",
    "summary", "tell", "weakness", "weaknesses", "work", "years",
}


def lexical_tokens(text: str) -> list[str]:
    """Tokenize text the same way lexical retrieval does, preserving order."""
    return _TOKEN.findall(text.lower())


def lexical_query_terms(query: str) -> set[str]:
    return set(lexical_tokens(query)) - _QUERY_STOP_WORDS


def bm25_rank(query: str, candidates: list[Chunk], top_k: int) -> list[Chunk]:
    """Rank already-filtered candidates; callers enforce ownership and document scope."""
    query_terms = lexical_query_terms(query)
    if not query_terms:
        return candidates[:top_k]
    term_counts = [Counter(_TOKEN.findall(chunk.text.lower())) for chunk in candidates]
    if not term_counts:
        return []
    lengths = [sum(counts.values()) for counts in term_counts]
    average_length = sum(lengths) / len(lengths)
    if not average_length:
        return []
    frequencies = {
        term: sum(term in counts for counts in term_counts)
        for term in query_terms
    }
    scores = []
    for chunk, counts, length in zip(candidates, term_counts, lengths):
        score = 0.0
        for term in sorted(query_terms):
            count = counts[term]
            if count:
                idf = log(1 + (len(candidates) - frequencies[term] + 0.5) / (frequencies[term] + 0.5))
                score += idf * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * length / average_length))
        if score:
            scores.append((score, chunk))
    scores.sort(key=lambda item: item[0], reverse=True)
    return [chunk for _, chunk in scores[:top_k]]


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
        candidates = [
            chunk for chunk in list(self._chunks.values())
            if chunk.owner_id == owner_id
            and (document_type is None or chunk.document_type == document_type)
            and (document_id is None or chunk.document_id == document_id)
        ]
        return bm25_rank(query, candidates, top_k)

def extract_candidate_terms(text: str) -> set[str]:
    stop_words = {"and", "the", "with", "for", "from", "that", "this", "you", "are"}
    return {
        term for term in re.findall(r"\b[a-zA-Z][a-zA-Z0-9+#.-]{1,}\b", text.lower())
        if term not in stop_words
    }
