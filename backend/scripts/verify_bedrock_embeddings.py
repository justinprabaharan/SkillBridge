from __future__ import annotations

import argparse
import json
import sys
from math import sqrt

from app.config import get_settings
from app.embeddings import (
    EmbeddingProviderError,
    TitanTextEmbeddingsV2Provider,
)


CONFIRMATION = "I_APPROVE_ONE_SYNTHETIC_TITAN_EMBEDDING_CALL"
SYNTHETIC_TEXT = (
    "Synthetic SkillBridge test document: a fictional candidate builds "
    "Python APIs and uses PostgreSQL."
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify one synthetic Amazon Titan Text Embeddings V2 request."
    )
    parser.add_argument(
        "--execute-live",
        action="store_true",
        help="Make exactly one paid Bedrock embedding request using fixed synthetic text.",
    )
    parser.add_argument(
        "--confirmation",
        default="",
        help="Must equal the explicit confirmation string shown by the plan-only mode.",
    )
    args = parser.parse_args()

    if not args.execute_live:
        print(json.dumps({
            "mode": "plan-only",
            "aws_call": False,
            "model_id": "amazon.titan-embed-text-v2:0",
            "input": "fixed synthetic text",
            "expected_requests": 1,
            "confirmation_required": CONFIRMATION,
        }, indent=2))
        return 0

    if args.confirmation != CONFIRMATION:
        parser.error("Live execution requires the exact --confirmation value.")

    settings = get_settings()
    if not settings.aws_region:
        parser.error("Set AWS_REGION before live execution.")
    settings.embedding_live_execution_enabled = True
    try:
        result = TitanTextEmbeddingsV2Provider(settings).embed(SYNTHETIC_TEXT)
    except (EmbeddingProviderError, ValueError) as exc:
        print(f"Embedding verification failed: {exc}", file=sys.stderr)
        return 1

    norm = sqrt(sum(value * value for value in result.embedding))
    print(json.dumps({
        "mode": "live",
        "model_id": result.model_id,
        "region": settings.aws_region,
        "dimensions": result.dimensions,
        "input_tokens": result.input_tokens,
        "latency_ms": result.latency_ms,
        "vector_l2_norm": round(norm, 6),
        "request_count": 1,
        "retry_count": 0,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
