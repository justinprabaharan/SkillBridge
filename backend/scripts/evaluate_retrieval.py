"""Offline retrieval evaluation over the synthetic golden fixture.

Run from `backend`: python -m scripts.evaluate_retrieval
No network, database or AWS call is made. Embeddings are hand-assigned fixture
vectors, so the results measure ranking and fusion behaviour, not the quality of
a real embedding model.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from math import isfinite, sqrt
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DATASET = BACKEND_ROOT / "tests" / "fixtures" / "retrieval_golden.json"

sys.path.insert(0, str(BACKEND_ROOT))

from app.models import Chunk, Document, DocumentType  # noqa: E402
from app.retrieval import (  # noqa: E402
    HybridRetriever,
    LexicalRetriever,
    VectorHit,
    VectorSearchResult,
)
from app.store import bm25_rank  # noqa: E402

MODES = ("lexical", "vector", "hybrid")


class InMemoryVectorCatalog:
    """Offline stand-in that applies the same scoping rules as the PostgreSQL catalog."""

    def __init__(self) -> None:
        self._rows: list[tuple[Chunk, tuple[float, ...] | None, bool]] = []

    def add(
        self,
        chunk: Chunk,
        vector: Sequence[float] | None,
        *,
        current: bool = True,
    ) -> None:
        self._rows.append(
            (chunk, tuple(vector) if vector is not None else None, current)
        )

    def _scoped(
        self,
        owner_id: str,
        document_type: DocumentType | None,
        document_id: str | None,
    ) -> list[tuple[Chunk, tuple[float, ...] | None]]:
        return [
            (chunk, vector)
            for chunk, vector, current in self._rows
            if current
            and chunk.owner_id == owner_id
            and (document_type is None or chunk.document_type == document_type)
            and (document_id is None or chunk.document_id == document_id)
        ]

    def search(
        self,
        query: str,
        *,
        owner_id: str,
        top_k: int = 5,
        document_type: DocumentType | None = None,
        document_id: str | None = None,
    ) -> list[Chunk]:
        scoped = self._scoped(owner_id, document_type, document_id)
        return bm25_rank(query, [chunk for chunk, _ in scoped], top_k)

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
    ) -> VectorSearchResult:
        scoped = self._scoped(owner_id, document_type, document_id)
        ranked: list[VectorHit] = []
        unembedded = 0
        for chunk, vector in scoped:
            distance = _cosine_distance(query_vector, vector)
            if distance is None:
                unembedded += 1
            else:
                ranked.append(VectorHit(chunk, distance))
        ranked.sort(key=lambda hit: (hit.distance, hit.chunk.chunk_sequence, hit.chunk.id))
        return VectorSearchResult(tuple(ranked[:top_k]), unembedded)


def _cosine_distance(
    left: Sequence[float], right: Sequence[float] | None
) -> float | None:
    if right is None or len(left) != len(right):
        return None
    norm = sqrt(sum(a * a for a in left)) * sqrt(sum(b * b for b in right))
    if not norm or not isfinite(norm):
        return None
    return 1 - sum(a * b for a, b in zip(left, right)) / norm


class FixtureEmbedder:
    """Maps each fixture query to its hand-assigned vector."""

    def __init__(self, embedding: dict[str, Any], vectors: dict[str, list[float]]) -> None:
        self.model_id: str = embedding["model_id"]
        self.preprocessing_version: str = embedding["preprocessing_version"]
        self.dimensions: int = embedding["dimensions"]
        self._vectors = vectors

    def embed_query(self, query: str) -> tuple[float, ...]:
        return tuple(float(value) for value in self._vectors[query])


def load_dataset(path: Path = DATASET) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_corpus(
    dataset: dict[str, Any],
) -> tuple[InMemoryVectorCatalog, dict[str, Document]]:
    catalog = InMemoryVectorCatalog()
    documents: dict[str, Document] = {}
    for spec in dataset["documents"]:
        document_type = DocumentType(spec["type"])
        chunks = [
            Chunk(
                id=item["id"],
                document_id=spec["id"],
                owner_id=spec["owner"],
                document_type=document_type,
                text=item["text"],
                chunk_sequence=index,
                filename=spec["filename"],
            )
            for index, item in enumerate(spec["chunks"], start=1)
        ]
        documents[spec["id"]] = Document(
            id=spec["id"],
            owner_id=spec["owner"],
            filename=spec["filename"],
            document_type=document_type,
            content_type="text/plain",
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            chunks=chunks,
        )
        for chunk, item in zip(chunks, spec["chunks"]):
            catalog.add(chunk, item["vector"], current=item.get("current", True))
    return catalog, documents


def evaluate(dataset: dict[str, Any]) -> dict[str, Any]:
    catalog, documents = build_corpus(dataset)
    k: int = dataset["top_k"]
    embedder = FixtureEmbedder(
        dataset["embedding"],
        {case["query"]: case["query_vector"] for case in dataset["cases"]},
    )
    lexical = LexicalRetriever(catalog)
    hybrid = HybridRetriever(catalog, embedder)
    chunk_owner = {
        chunk.id: (document.id, document.owner_id, document.filename)
        for document in documents.values()
        for chunk in document.chunks
    }
    stale_ids = {
        item["id"]
        for spec in dataset["documents"]
        for item in spec["chunks"]
        if item.get("current") is False
    }

    case_results: list[dict[str, Any]] = []
    for case in dataset["cases"]:
        document = documents[case["document"]]
        owner, query = case["owner"], case["query"]
        returned: dict[str, list[str]] = {
            "lexical": [
                chunk.id
                for chunk in lexical.retrieve(
                    query, owner_id=owner, documents=[document], top_k=k
                ).chunks
            ],
            "vector": [
                hit.chunk.id
                for hit in catalog.vector_search(
                    embedder.embed_query(query),
                    owner_id=owner,
                    model_id=embedder.model_id,
                    preprocessing_version=embedder.preprocessing_version,
                    top_k=k,
                    document_type=document.document_type,
                    document_id=document.id,
                ).hits
            ],
        }
        result = hybrid.retrieve(query, owner_id=owner, documents=[document], top_k=k)
        returned["hybrid"] = [chunk.id for chunk in result.chunks]
        summary = result.summary
        assert summary is not None
        attributed = [
            chunk_owner.get(chunk.id) == (document.id, owner, document.filename)
            and chunk.id not in stale_ids
            for chunk in result.chunks
        ]
        case_results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "relevant": case["relevant"],
                "returned": returned,
                "forbidden_returned": sorted(
                    set(case.get("forbidden", [])) & set(returned["hybrid"])
                ),
                "attributed": sum(attributed),
                "returned_hybrid": len(attributed),
                "insufficient_expected": bool(case.get("expect_insufficient")),
                "insufficient_actual": summary.insufficient_evidence,
                "relevance_status": summary.relevance_status,
                "abstained": not result.chunks,
                "duplicates": len(returned["hybrid"]) - len(set(returned["hybrid"])),
            }
        )

    scored = [case for case in case_results if case["relevant"]]
    metrics: dict[str, dict[str, float]] = {}
    for mode in MODES:
        recalls, precisions, reciprocal_ranks, hits = [], [], [], []
        for case in scored:
            relevant = set(case["relevant"])
            ranked = case["returned"][mode]
            found = [chunk_id for chunk_id in ranked if chunk_id in relevant]
            recalls.append(len(set(found)) / len(relevant))
            precisions.append(len(found) / len(ranked) if ranked else 0.0)
            first = next(
                (rank for rank, chunk_id in enumerate(ranked, 1) if chunk_id in relevant),
                None,
            )
            reciprocal_ranks.append(1 / first if first else 0.0)
            hits.append(1.0 if found else 0.0)
        count = len(scored)
        metrics[mode] = {
            "recall_at_k": round(sum(recalls) / count, 4),
            "precision_at_k": round(sum(precisions) / count, 4),
            "mrr": round(sum(reciprocal_ranks) / count, 4),
            "hit_rate": round(sum(hits) / count, 4),
        }

    returned_total = sum(case["returned_hybrid"] for case in case_results)
    unsupported_cases = [case for case in case_results if not case["relevant"]]
    return {
        "top_k": k,
        "cases": len(case_results),
        "scored_cases": len(scored),
        "metrics": metrics,
        "source_attribution_correctness": (
            sum(case["attributed"] for case in case_results) / returned_total
            if returned_total
            else 1.0
        ),
        "insufficient_evidence_correct": sum(
            case["insufficient_expected"] == case["insufficient_actual"]
            for case in case_results
        ),
        "forbidden_chunks_returned": sum(
            len(case["forbidden_returned"]) for case in case_results
        ),
        "duplicate_chunks_returned": sum(case["duplicates"] for case in case_results),
        "unsupported_query_evidence_exposure_rate": (
            sum(case["returned_hybrid"] > 0 for case in unsupported_cases)
            / len(unsupported_cases)
            if unsupported_cases
            else 0.0
        ),
        "case_results": case_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    arguments = parser.parse_args()
    print(json.dumps(evaluate(load_dataset(arguments.dataset)), indent=2))


if __name__ == "__main__":
    main()
