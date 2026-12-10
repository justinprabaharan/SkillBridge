"""Calibrate the vector-only cosine-distance ceiling with live Titan embeddings.

The offline retrieval fixtures use hand-assigned vectors, so they cannot justify
a distance threshold.  This script embeds a small, fixed synthetic corpus and a
fixed set of questions with the configured Titan model, then sweeps candidate
ceilings to measure how well each one separates supporting passages from
unsupported (including topically similar) passages.

It makes no Bedrock call unless ``--execute-live`` is passed.  The run is
bounded: each unique text is embedded exactly once (``EMBEDDING_CALLS`` total)
and the results are reported as JSON.  It does not change application settings.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from math import sqrt
from pathlib import Path
from typing import Any, TypedDict

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.config import get_settings  # noqa: E402
from app.embeddings import (  # noqa: E402
    EmbeddingProviderError,
    TitanTextEmbeddingsV2Provider,
)

EMBEDDING_CALLS = 20
CONFIRMATION = "I_APPROVE_BOUNDED_TITAN_CALIBRATION"


class Chunk(TypedDict):
    id: str
    text: str
    kind: str


class Query(TypedDict):
    id: str
    text: str
    supported: tuple[str, ...]
    # Lexically or topically similar but not supporting the asked claim.
    hard_negatives: tuple[str, ...]


# Synthetic resume and job passages.  No real candidate data is used.
CORPUS: tuple[Chunk, ...] = (
    {
        "id": "r1",
        "kind": "resume",
        "text": "Built and operated REST APIs in Python with FastAPI for shipment tracking.",
    },
    {
        "id": "r2",
        "kind": "resume",
        "text": "Deployed containerized services on Amazon Web Services using EC2 and S3.",
    },
    {
        "id": "r3",
        "kind": "resume",
        "text": "Designed relational schemas and tuned PostgreSQL query plans for reporting.",
    },
    {
        "id": "r4",
        "kind": "resume",
        "text": "Mentored four junior engineers and ran weekly planning sessions.",
    },
    {
        "id": "r5",
        "kind": "resume",
        "text": "Wrote Python batch jobs that reconcile daily freight invoices.",
    },
    {
        "id": "r6",
        "kind": "resume",
        "text": "Implemented OAuth 2.0 authentication for customer-facing portals.",
    },
    {
        "id": "r7",
        "kind": "resume",
        "text": "Holds an AWS Certified Solutions Architect - Associate certification.",
    },
    {
        "id": "r8",
        "kind": "resume",
        "text": "Managed Kafka event streams for real-time shipment status updates.",
    },
    {
        "id": "r9",
        "kind": "resume",
        "text": "Built React dashboards for operations reporting.",
    },
    {
        "id": "r10",
        "kind": "resume",
        "text": "Worked as an individual contributor without direct reports.",
    },
    {
        "id": "j1",
        "kind": "job",
        "text": "The role requires Python and FastAPI experience building production APIs.",
    },
    {
        "id": "j2",
        "kind": "job",
        "text": "Cloud infrastructure experience on a major cloud provider is required.",
    },
)

QUERIES: tuple[Query, ...] = (
    {
        "id": "q1",
        "text": "Did the candidate build APIs with Python?",
        "supported": ("r1",),
        "hard_negatives": (),
    },
    {
        "id": "q2",
        "text": "Has the candidate run workloads on AWS cloud infrastructure?",
        "supported": ("r2",),
        # A certification mentions AWS but does not show running workloads.
        "hard_negatives": ("r7",),
    },
    {
        "id": "q3",
        "text": "Does the candidate have experience optimizing database query performance?",
        "supported": ("r3",),
        "hard_negatives": (),
    },
    {
        "id": "q4",
        "text": "Has the candidate supervised or coached other engineers?",
        "supported": ("r4",),
        "hard_negatives": (),
    },
    {
        "id": "q5",
        "text": "Did the candidate work with streaming data platforms?",
        "supported": ("r8",),
        "hard_negatives": (),
    },
    {
        "id": "q6",
        "text": "Did the candidate hold a Kubernetes certification?",
        "supported": (),
        # Containers/AWS are topically close but not a Kubernetes certification.
        "hard_negatives": ("r2",),
    },
    {
        "id": "q7",
        "text": "Does the candidate have experience with quantum chemistry simulation?",
        "supported": (),
        "hard_negatives": (),
    },
    {
        # The exact semantic question used by the bounded live pilot.
        "id": "q8",
        "text": "Does the candidate have cloud infrastructure experience?",
        "supported": ("r2", "j2"),
        "hard_negatives": ("r7",),
    },
)


def cosine_distance(left: Sequence[float], right: Sequence[float]) -> float:
    norm = sqrt(sum(a * a for a in left)) * sqrt(sum(b * b for b in right))
    if not norm:
        raise ValueError("Cannot compute cosine distance for a zero vector.")
    return 1 - sum(a * b for a, b in zip(left, right)) / norm


def thresholds() -> tuple[float, ...]:
    return tuple(round(0.20 + 0.05 * index, 2) for index in range(13))


def evaluate(vectors: dict[str, tuple[float, ...]]) -> dict[str, object]:
    pairs: list[dict[str, Any]] = []
    max_supported = 0.0
    min_unsupported = 1.0
    for query in QUERIES:
        for chunk in CORPUS:
            distance = cosine_distance(vectors[query["id"]], vectors[chunk["id"]])
            supported = chunk["id"] in query["supported"]
            hard_negative = chunk["id"] in query["hard_negatives"]
            pairs.append(
                {
                    "query": query["id"],
                    "chunk": chunk["id"],
                    "distance": round(distance, 6),
                    "class": (
                        "supported"
                        if supported
                        else "hard_negative"
                        if hard_negative
                        else "unsupported"
                    ),
                }
            )
            if supported:
                max_supported = max(max_supported, distance)
            elif hard_negative:
                min_unsupported = min(min_unsupported, distance)

    supported_total = sum(1 for pair in pairs if pair["class"] == "supported")
    non_supporting_total = sum(1 for pair in pairs if pair["class"] != "supported")
    sweep: list[dict[str, Any]] = []
    for threshold in thresholds():
        supported_hits = false_positives = hard_false_positives = 0
        for pair in pairs:
            distance = float(pair["distance"])
            if pair["class"] == "supported":
                if distance < threshold:
                    supported_hits += 1
                continue
            if distance < threshold:
                false_positives += 1
                if pair["class"] == "hard_negative":
                    hard_false_positives += 1
        recall = supported_hits / supported_total
        false_positive_rate = false_positives / non_supporting_total
        sweep.append(
            {
                "threshold": threshold,
                "supported_recall": round(recall, 4),
                "non_supporting_false_positives": false_positives,
                "non_supporting_false_positive_rate": round(false_positive_rate, 4),
                "hard_negative_false_positives": hard_false_positives,
            }
        )

    # Policy fixed before looking at the sweep: keep the total non-supporting
    # false-positive rate at or below 8%, then maximise supporting recall.  On a
    # recall tie prefer the higher (more permissive) ceiling, because the sample
    # is small and extra headroom preserves out-of-sample paraphrases without
    # exceeding the false-positive budget.  If no ceiling meets the budget,
    # report the best compromise rather than inventing a value.
    within_budget = [
        item
        for item in sweep
        if float(item["non_supporting_false_positive_rate"]) <= 0.08
    ]
    candidates = within_budget or sweep
    recommended = sorted(
        candidates,
        key=lambda item: (
            -float(item["supported_recall"]),
            -float(item["threshold"]),
        ),
    )[0]

    return {
        "supported_pairs": sum(1 for pair in pairs if pair["class"] == "supported"),
        "hard_negative_pairs": sum(
            1 for pair in pairs if pair["class"] == "hard_negative"
        ),
        "unsupported_pairs": sum(
            1 for pair in pairs if pair["class"] == "unsupported"
        ),
        "max_supported_distance": round(max_supported, 6),
        "min_hard_negative_distance": round(min_unsupported, 6),
        "recommended_threshold": recommended["threshold"],
        "recommendation_basis": (
            "highest supporting recall with non-supporting false-positive rate "
            "at or below 8%, preferring extra recall headroom on ties"
            if within_budget
            else "no ceiling meets the 5% budget; best recall then lowest false-positive rate"
        ),
        "sweep": sweep,
        "pairs": pairs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute-live",
        action="store_true",
        help=f"Make exactly {EMBEDDING_CALLS} paid Titan embedding requests.",
    )
    parser.add_argument("--confirmation", default="")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    plan = {
        "mode": "plan-only",
        "aws_call": False,
        "model_id": get_settings().embedding_model_id,
        "region": get_settings().aws_region,
        "corpus_texts": len(CORPUS),
        "query_texts": len(QUERIES),
        "expected_requests": EMBEDDING_CALLS,
        "confirmation_required": CONFIRMATION,
    }
    if not args.execute_live:
        print(json.dumps(plan, indent=2))
        return 0
    if args.confirmation != CONFIRMATION:
        parser.error("Live execution requires the exact --confirmation value.")

    settings = get_settings()
    if not settings.aws_region:
        parser.error("Set AWS_REGION before live execution.")
    settings.embedding_live_execution_enabled = True
    provider = TitanTextEmbeddingsV2Provider(settings)
    vectors: dict[str, tuple[float, ...]] = {}
    requests = 0
    try:
        for chunk in CORPUS:
            vectors[chunk["id"]] = provider.embed(chunk["text"]).embedding
            requests += 1
        for query in QUERIES:
            vectors[query["id"]] = provider.embed(query["text"]).embedding
            requests += 1
    except (EmbeddingProviderError, ValueError) as exc:
        print(f"Calibration failed after {requests} requests: {exc}", file=sys.stderr)
        return 1
    if requests != EMBEDDING_CALLS:
        print(
            f"Aborting: expected {EMBEDDING_CALLS} requests, made {requests}.",
            file=sys.stderr,
        )
        return 1

    report = {
        "model_id": provider.model_id,
        "region": settings.aws_region,
        "dimensions": provider.dimensions,
        "normalized": all(
            abs(sqrt(sum(value * value for value in vector)) - 1.0) < 1e-5
            for vector in vectors.values()
        ),
        "requests": requests,
        **evaluate(vectors),
    }
    if args.report:
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "pairs"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
