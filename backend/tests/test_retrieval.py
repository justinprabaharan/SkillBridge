import pytest

from app.embedding_service import EmbeddingOperationError
from app.models import Chunk, Document, DocumentType
from app.retrieval import (
    HybridRetriever,
    LexicalRetriever,
    RetrievalUnavailableError,
    reciprocal_rank_fusion,
)
from datetime import datetime, timezone
from scripts.evaluate_retrieval import InMemoryVectorCatalog, evaluate, load_dataset

OWNER = "owner"
DOCUMENT = "doc"


def make_chunk(chunk_id: str, text: str, sequence: int = 1) -> Chunk:
    return Chunk(
        id=chunk_id,
        document_id=DOCUMENT,
        owner_id=OWNER,
        document_type=DocumentType.RESUME,
        text=text,
        chunk_sequence=sequence,
    )


def make_document() -> Document:
    return Document(
        id=DOCUMENT,
        owner_id=OWNER,
        filename="doc.txt",
        document_type=DocumentType.RESUME,
        content_type="text/plain",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


class FakeEmbedder:
    model_id = "fake-model"
    preprocessing_version = "fake-v1"
    dimensions = 2

    def __init__(self, vector: tuple[float, ...] = (1.0, 0.0), fail: bool = False) -> None:
        self.vector = vector
        self.fail = fail

    def embed_query(self, query: str) -> tuple[float, ...]:
        if self.fail:
            raise EmbeddingOperationError(
                "provider failed", operation_id="op", requests_made=1, input_tokens=0
            )
        return self.vector


def retrieve(
    catalog: InMemoryVectorCatalog, query: str, embedder: FakeEmbedder | None = None
):
    return HybridRetriever(catalog, embedder or FakeEmbedder()).retrieve(
        query, owner_id=OWNER, documents=[make_document()], top_k=3
    )


def test_fusion_deduplicates_and_ranks_chunks_found_by_both_retrievers() -> None:
    a, b, c = (make_chunk(name, name, i) for i, name in enumerate("abc", 1))

    fused = reciprocal_rank_fusion([a, b], [c, b], top_k=3)

    assert [chunk.id for chunk in fused] == ["b", "a", "c"]


def test_fusion_breaks_equal_scores_by_chunk_sequence() -> None:
    first, second = make_chunk("first", "x", 1), make_chunk("second", "y", 2)

    assert [c.id for c in reciprocal_rank_fusion([second], [first], 2)] == [
        "first",
        "second",
    ]
    assert [c.id for c in reciprocal_rank_fusion([first], [second], 2)] == [
        "first",
        "second",
    ]


def test_fusion_limits_results_to_top_k() -> None:
    chunks = [make_chunk(f"c{i}", "x", i) for i in range(1, 6)]

    assert len(reciprocal_rank_fusion(chunks, [], top_k=2)) == 2


def test_hybrid_marks_semantic_only_candidates_uncertain() -> None:
    catalog = InMemoryVectorCatalog()
    catalog.add(make_chunk("cloud", "Deployed on Amazon Web Services", 1), (1.0, 0.0))
    catalog.add(make_chunk("people", "Mentored junior engineers", 2), (0.0, 1.0))

    result = retrieve(catalog, "cloud infrastructure")

    assert result.chunks == ()
    assert result.summary is not None
    assert result.summary.lexical_candidates == 0
    assert result.summary.vector_candidates == 2
    assert result.summary.relevance_status == "uncertain"
    assert result.summary.insufficient_evidence is False


def test_hybrid_ignores_unranked_lexical_fallback_for_stop_word_queries() -> None:
    catalog = InMemoryVectorCatalog()
    catalog.add(make_chunk("near", "alpha", 1), (1.0, 0.0))
    catalog.add(make_chunk("far", "beta", 2), (0.0, 1.0))

    result = retrieve(catalog, "what experience")

    assert result.summary is not None
    assert result.summary.lexical_candidates == 0
    assert result.summary.relevance_status == "uncertain"
    assert result.chunks == ()


def test_hybrid_reports_missing_embeddings_and_keeps_lexical_results() -> None:
    catalog = InMemoryVectorCatalog()
    catalog.add(make_chunk("unembedded", "Kubernetes operator", 1), None)

    result = retrieve(catalog, "Kubernetes")

    assert [chunk.id for chunk in result.chunks] == ["unembedded"]
    assert result.summary is not None
    assert result.summary.degraded is True
    assert result.summary.unembedded_chunks == 1
    assert result.summary.insufficient_evidence is False
    assert result.summary.relevance_status == "relevant"


def test_hybrid_marks_insufficient_evidence_when_nothing_is_retrieved() -> None:
    result = retrieve(InMemoryVectorCatalog(), "Kubernetes")

    assert result.chunks == ()
    assert result.summary is not None
    assert result.summary.insufficient_evidence is True
    assert result.summary.relevance_status == "none"


def test_hybrid_does_not_claim_insufficient_evidence_when_chunks_lack_embeddings() -> None:
    catalog = InMemoryVectorCatalog()
    catalog.add(make_chunk("unindexed", "Mentoring", 1), None)

    result = retrieve(catalog, "Kubernetes")

    assert result.chunks == ()
    assert result.summary is not None
    assert result.summary.degraded is True
    assert result.summary.insufficient_evidence is False
    assert result.summary.relevance_status == "uncertain"


def test_hybrid_fails_instead_of_falling_back_when_query_embedding_fails() -> None:
    catalog = InMemoryVectorCatalog()
    catalog.add(make_chunk("match", "Kubernetes", 1), (1.0, 0.0))

    with pytest.raises(RetrievalUnavailableError):
        retrieve(catalog, "Kubernetes", FakeEmbedder(fail=True))


@pytest.mark.parametrize("vector", [(1.0, 0.0, 0.0), (0.0, 0.0)])
def test_hybrid_rejects_query_vectors_with_wrong_dimensions_or_no_direction(
    vector: tuple[float, ...],
) -> None:
    with pytest.raises(RetrievalUnavailableError):
        retrieve(InMemoryVectorCatalog(), "Kubernetes", FakeEmbedder(vector))


def test_hybrid_order_is_stable_across_repeated_calls() -> None:
    catalog = InMemoryVectorCatalog()
    for index in range(1, 5):
        catalog.add(make_chunk(f"c{index}", "same words", index), (1.0, 0.0))

    runs = {tuple(c.id for c in retrieve(catalog, "same words").chunks) for _ in range(5)}

    assert runs == {("c1", "c2", "c3")}


def test_lexical_retriever_matches_catalog_bm25_ranking() -> None:
    catalog = InMemoryVectorCatalog()
    catalog.add(make_chunk("hit", "Kubernetes operator", 1), None)
    catalog.add(make_chunk("miss", "Mentoring", 2), None)

    result = LexicalRetriever(catalog).retrieve(
        "Kubernetes", owner_id=OWNER, documents=[make_document()], top_k=3
    )

    assert [chunk.id for chunk in result.chunks] == ["hit"]
    assert result.summary is None


def test_golden_dataset_respects_scope_attribution_and_insufficient_evidence() -> None:
    report = evaluate(load_dataset())

    assert report["forbidden_chunks_returned"] == 0
    assert report["duplicate_chunks_returned"] == 0
    assert report["source_attribution_correctness"] == 1.0
    assert report["insufficient_evidence_correct"] == report["cases"]


def test_golden_dataset_abstains_on_unverified_vector_only_candidates() -> None:
    report = evaluate(load_dataset())
    irrelevant = next(
        case for case in report["case_results"] if case["id"] == "irrelevant-query"
    )
    lexical_overlap = next(
        case
        for case in report["case_results"]
        if case["id"] == "unsupported-lexical-overlap"
    )

    assert irrelevant["returned"]["hybrid"] == []
    assert irrelevant["relevance_status"] == "uncertain"
    assert irrelevant["abstained"] is True
    assert lexical_overlap["returned"]["hybrid"] == ["ra-2"]
    assert lexical_overlap["abstained"] is False
    assert report["unsupported_query_evidence_exposure_rate"] == 0.2
