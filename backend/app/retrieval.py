"""Lexical and hybrid (BM25 + vector) retrieval over owner-scoped documents."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Protocol

from .embedding_service import EmbeddingInputError, EmbeddingOperationError
from .models import Chunk, Document, DocumentType, RetrievalSummary
from .store import lexical_query_terms

logger = logging.getLogger(__name__)

# Reciprocal Rank Fusion constant from Cormack et al. (2009); it damps the weight
# of top ranks so neither retriever dominates and needs no score calibration.
RRF_K = 60
# Candidates taken from each retriever per document before fusion.
CANDIDATE_POOL = 10
# Cosine-distance ceiling for vector-only evidence.  A chunk that BM25 did not
# return may reach generation only when it is closer than this ceiling (cosine
# similarity above 0.25).  The value is calibrated against live Titan Text
# Embeddings V2 distances in docs/evidence/vector-threshold-calibration.json:
# supporting paraphrases measured 0.237-0.794, unrelated passages had a median
# of 0.870, and 0.75 is the smallest tested ceiling that admits the live
# pilot's supporting chunk (0.713) while staying below the next unrelated
# cluster (0.830) and keeping non-supporting admissions near 8%.  A distance
# cannot prove a passage supports a specific claim, so the gate only removes
# clearly weak vector candidates; lexical matches are not subject to it.
VECTOR_ONLY_DISTANCE_CEILING = 0.75

INSUFFICIENT_EVIDENCE_ANSWER = (
    "No sufficiently relevant evidence was found in the selected documents."
)
UNCERTAIN_RELEVANCE_ANSWER = (
    "Retrieved passages could not be verified as relevant, so I cannot answer reliably."
)


class RetrievalUnavailableError(RuntimeError):
    """Vector retrieval could not run; hybrid retrieval never falls back silently."""


@dataclass(frozen=True)
class VectorHit:
    chunk: Chunk
    distance: float


@dataclass(frozen=True)
class VectorSearchResult:
    hits: tuple[VectorHit, ...]
    # Current chunks in scope that have no usable embedding for the active model.
    unembedded_chunks: int


class LexicalCatalog(Protocol):
    def search(
        self,
        query: str,
        *,
        owner_id: str,
        top_k: int = 5,
        document_type: DocumentType | None = None,
        document_id: str | None = None,
    ) -> list[Chunk]: ...


class VectorCatalog(LexicalCatalog, Protocol):
    def vector_search(
        self,
        query_vector: Sequence[float],
        *,
        owner_id: str,
        model_id: str,
        preprocessing_version: str,
        top_k: int,
        document_type: DocumentType | None = None,
        document_id: str | None = None,
    ) -> VectorSearchResult: ...


class QueryEmbedder(Protocol):
    model_id: str
    dimensions: int
    preprocessing_version: str

    def embed_query(self, query: str) -> tuple[float, ...]: ...


@dataclass(frozen=True)
class RetrievalResult:
    chunks: tuple[Chunk, ...]
    summary: RetrievalSummary | None = None


class Retriever(Protocol):
    def retrieve(
        self,
        query: str,
        *,
        owner_id: str,
        documents: Sequence[Document],
        top_k: int,
    ) -> RetrievalResult: ...


def _chunk_is_in_scope(
    chunk: Chunk, document: Document, owner_id: str
) -> bool:
    """Do not trust a catalog to enforce the selected document and owner."""
    return (
        chunk.owner_id == owner_id
        and chunk.document_id == document.id
        and chunk.document_type == document.document_type
    )


def _vector_only_is_strong_enough(distance: float) -> bool:
    return isfinite(distance) and distance < VECTOR_ONLY_DISTANCE_CEILING


def finalize_retrieval_summary(
    summary: RetrievalSummary | None, *, final_evidence_count: int
) -> RetrievalSummary | None:
    """Describe the evidence that actually reached generation or abstention.

    Retrieval candidate counts stay as observed.  Relevance is re-derived from
    the final, focus-filtered and augmented evidence list: non-empty evidence is
    relevant; empty evidence is never left marked relevant, but an embedding or
    candidate gap remains ``uncertain`` rather than claiming no evidence exists.
    """
    if summary is None:
        return None
    if final_evidence_count > 0:
        return summary.model_copy(
            update={"insufficient_evidence": False, "relevance_status": "relevant"}
        )
    if summary.insufficient_evidence:
        return summary
    return summary.model_copy(
        update={"insufficient_evidence": False, "relevance_status": "uncertain"}
    )


def reciprocal_rank_fusion(
    lexical: Sequence[Chunk],
    vector: Sequence[Chunk],
    top_k: int,
    *,
    preferred_keys: frozenset[tuple[str, str]] = frozenset(),
) -> list[Chunk]:
    """Fuse two ranked lists, de-duplicating chunks.

    Equal fused scores break by preferred (lexically supported) chunks first,
    then by document order.  The preference only applies to exact ties, so a
    weakly ranked lexical chunk never outranks a stronger vector result.
    """
    scores: dict[tuple[str, str], float] = {}
    chunks: dict[tuple[str, str], Chunk] = {}
    for ranked in (lexical, vector):
        for rank, chunk in enumerate(ranked, start=1):
            key = (chunk.document_id, chunk.id)
            chunks[key] = chunk
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
    ordered = sorted(
        scores,
        key=lambda key: (
            -scores[key],
            0 if key in preferred_keys else 1,
            chunks[key].document_id,
            chunks[key].chunk_sequence,
            chunks[key].id,
        ),
    )
    return [chunks[key] for key in ordered[:top_k]]


class LexicalRetriever:
    """BM25 retrieval per selected document; the original retrieval behaviour."""

    def __init__(self, catalog: LexicalCatalog) -> None:
        self.catalog = catalog

    def retrieve(
        self,
        query: str,
        *,
        owner_id: str,
        documents: Sequence[Document],
        top_k: int,
    ) -> RetrievalResult:
        return RetrievalResult(
            tuple(
                chunk
                for document in documents
                for chunk in self.catalog.search(
                    query,
                    top_k=top_k,
                    document_type=document.document_type,
                    owner_id=owner_id,
                    document_id=document.id,
                )
            )
        )


class HybridRetriever:
    """BM25 plus pgvector cosine retrieval fused with Reciprocal Rank Fusion."""

    def __init__(self, catalog: VectorCatalog, embedder: QueryEmbedder) -> None:
        self.catalog = catalog
        self.embedder = embedder

    def retrieve(
        self,
        query: str,
        *,
        owner_id: str,
        documents: Sequence[Document],
        top_k: int,
    ) -> RetrievalResult:
        if top_k < 1:
            raise ValueError("top_k must be positive.")
        query_vector = self._embed(query)
        # Without searchable terms BM25 returns unranked leading chunks, which is not evidence.
        use_lexical = bool(lexical_query_terms(query))
        selected: list[Chunk] = []
        lexical_total = vector_total = unembedded = 0
        for document in documents:
            lexical = (
                [
                    chunk
                    for chunk in self.catalog.search(
                        query,
                        top_k=CANDIDATE_POOL,
                        document_type=document.document_type,
                        owner_id=owner_id,
                        document_id=document.id,
                    )
                    if _chunk_is_in_scope(chunk, document, owner_id)
                ]
                if use_lexical
                else []
            )
            vector = self.catalog.vector_search(
                query_vector,
                owner_id=owner_id,
                model_id=self.embedder.model_id,
                preprocessing_version=self.embedder.preprocessing_version,
                top_k=CANDIDATE_POOL,
                document_type=document.document_type,
                document_id=document.id,
            )
            vector_hits = [
                hit
                for hit in vector.hits
                if _chunk_is_in_scope(hit.chunk, document, owner_id)
            ]
            lexical_total += len(lexical)
            vector_total += len(vector_hits)
            unembedded += vector.unembedded_chunks
            lexical_ids = {(chunk.document_id, chunk.id) for chunk in lexical}
            vector_only_ids = {
                (hit.chunk.document_id, hit.chunk.id)
                for hit in vector_hits
                if _vector_only_is_strong_enough(hit.distance)
            }
            fused = reciprocal_rank_fusion(
                lexical,
                [hit.chunk for hit in vector_hits],
                len(lexical) + len(vector_hits),
                preferred_keys=frozenset(lexical_ids),
            )
            # A vector hit may contribute its own evidence only when it passes
            # the provisional relevance ceiling; lexical evidence is unchanged.
            eligible = [
                chunk
                for chunk in fused
                if (chunk.document_id, chunk.id) in lexical_ids
                or (chunk.document_id, chunk.id) in vector_only_ids
            ]
            selected.extend(eligible[:top_k])
        has_candidates = lexical_total > 0 or vector_total > 0 or unembedded > 0
        summary = RetrievalSummary(
            lexical_candidates=lexical_total,
            vector_candidates=vector_total,
            unembedded_chunks=unembedded,
            degraded=unembedded > 0,
            insufficient_evidence=not selected and not has_candidates,
            relevance_status=(
                "relevant"
                if selected
                else "uncertain"
                if has_candidates
                else "none"
            ),
        )
        logger.log(
            logging.WARNING if summary.degraded else logging.INFO,
            "Hybrid retrieval completed",
            extra={
                "model_id": self.embedder.model_id,
                "lexical_candidates": lexical_total,
                "vector_candidates": vector_total,
                "unembedded_chunks": unembedded,
                "degraded": summary.degraded,
                "returned_chunks": len(selected),
            },
        )
        return RetrievalResult(tuple(selected), summary)

    def _embed(self, query: str) -> tuple[float, ...]:
        try:
            vector = self.embedder.embed_query(query)
        except (EmbeddingOperationError, EmbeddingInputError):
            logger.error("Query embedding failed; hybrid retrieval is unavailable.")
            raise RetrievalUnavailableError("Query embedding failed.") from None
        if len(vector) != self.embedder.dimensions or not any(vector):
            raise RetrievalUnavailableError("Query embedding is unusable.")
        return vector
