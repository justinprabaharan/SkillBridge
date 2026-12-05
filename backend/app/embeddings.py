from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from time import perf_counter_ns
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    ConnectionClosedError,
    CredentialRetrievalError,
    EndpointConnectionError,
    NoCredentialsError,
    PartialCredentialsError,
    ReadTimeoutError,
    SSOTokenLoadError,
    TokenRetrievalError,
    UnauthorizedSSOTokenError,
)

from .config import Settings


logger = logging.getLogger(__name__)
TITAN_TEXT_EMBEDDINGS_V2_MODEL_ID = "amazon.titan-embed-text-v2:0"
TITAN_TEXT_EMBEDDINGS_V2_DIMENSIONS = frozenset({256, 512, 1024})
TITAN_TEXT_EMBEDDINGS_V2_MAX_INPUT_TOKENS = 8192


@dataclass(frozen=True)
class EmbeddingResult:
    embedding: tuple[float, ...]
    input_tokens: int
    model_id: str
    dimensions: int
    latency_ms: int


class EmbeddingProvider(Protocol):
    def embed(self, text: str) -> EmbeddingResult: ...

    def embed_many(self, texts: Sequence[str]) -> tuple[EmbeddingResult, ...]: ...


class EmbeddingProviderError(RuntimeError):
    """A safe embedding-provider failure without input or credential data."""


class TitanTextEmbeddingsV2Provider:
    """Single-region Titan Text Embeddings V2 client with one attempt per input."""

    def __init__(self, settings: Settings) -> None:
        region = (settings.aws_region or "").strip()
        model_id = settings.embedding_model_id.strip()
        dimensions = settings.embedding_dimensions
        if not region:
            raise ValueError("AWS_REGION is required for Bedrock embeddings.")
        if model_id != TITAN_TEXT_EMBEDDINGS_V2_MODEL_ID:
            raise ValueError(
                "Only amazon.titan-embed-text-v2:0 is supported by this provider."
            )
        if dimensions not in TITAN_TEXT_EMBEDDINGS_V2_DIMENSIONS:
            raise ValueError("Titan Text Embeddings V2 dimensions must be 256, 512, or 1024.")
        self.region = region
        self.live_execution_enabled = settings.embedding_live_execution_enabled
        self.model_id = model_id
        self.dimensions = dimensions
        self.timeout = settings.embedding_timeout_seconds

    def embed(self, text: str) -> EmbeddingResult:
        self._validate_text(text)
        if not self.live_execution_enabled:
            raise EmbeddingProviderError(
                "Live embedding execution is disabled; explicitly enable it in settings."
            )
        try:
            client = boto3.client(
                "bedrock-runtime",
                region_name=self.region,
                config=Config(
                    connect_timeout=self.timeout,
                    read_timeout=self.timeout,
                    retries={"mode": "standard", "total_max_attempts": 1},
                ),
            )
            request_started_ns = perf_counter_ns()
            response = client.invoke_model(
                modelId=self.model_id,
                body=json.dumps(
                    {
                        "inputText": text,
                        "dimensions": self.dimensions,
                        "normalize": True,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                accept="application/json",
                contentType="application/json",
            )
            latency_ms = max(
                0, (perf_counter_ns() - request_started_ns) // 1_000_000
            )
            response_body = response.get("body")
            if response_body is None or not callable(getattr(response_body, "read", None)):
                raise EmbeddingProviderError(
                    "Bedrock embeddings returned an unexpected response."
                )
            payload = json.loads(response_body.read())
        except EmbeddingProviderError:
            raise
        except (
            NoCredentialsError,
            PartialCredentialsError,
            CredentialRetrievalError,
            SSOTokenLoadError,
            TokenRetrievalError,
            UnauthorizedSSOTokenError,
        ):
            raise EmbeddingProviderError(
                "AWS credentials are missing, incomplete, or unavailable."
            ) from None
        except (ConnectTimeoutError, ReadTimeoutError):
            raise EmbeddingProviderError("Bedrock embedding request timed out.") from None
        except (EndpointConnectionError, ConnectionClosedError):
            raise EmbeddingProviderError(
                "Could not connect to the Bedrock Runtime endpoint."
            ) from None
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {
                "UnrecognizedClientException",
                "InvalidSignatureException",
                "InvalidClientTokenId",
                "SignatureDoesNotMatch",
                "ExpiredTokenException",
                "ExpiredToken",
                "IncompleteSignature",
            }:
                message = "AWS authentication failed; check the configured credentials."
            elif code in {"AccessDeniedException", "AccessDenied"}:
                message = "Bedrock access denied; check IAM permissions and model access."
            elif code in {"ThrottlingException", "TooManyRequestsException"}:
                message = "Bedrock embedding request was throttled; try again later."
            elif code in {"ModelTimeoutException", "RequestTimeout", "RequestTimeoutException"}:
                message = "Bedrock embedding request timed out."
            elif code in {"ValidationException", "ResourceNotFoundException"}:
                message = "Bedrock rejected the embedding request; check model, region, and input."
            else:
                message = "Bedrock embedding service request failed."
            raise EmbeddingProviderError(message) from None
        except (BotoCoreError, ValueError, TypeError, KeyError, AttributeError):
            raise EmbeddingProviderError(
                "Bedrock embeddings returned an invalid response or client error."
            ) from None

        embedding = payload.get("embedding") if isinstance(payload, dict) else None
        input_tokens = payload.get("inputTextTokenCount") if isinstance(payload, dict) else None
        if (
            not isinstance(embedding, list)
            or len(embedding) != self.dimensions
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                for value in embedding
            )
            or type(input_tokens) is not int
            or not 1 <= input_tokens <= TITAN_TEXT_EMBEDDINGS_V2_MAX_INPUT_TOKENS
        ):
            raise EmbeddingProviderError(
                "Bedrock embeddings returned an invalid vector or token count."
            )

        result = EmbeddingResult(
            embedding=tuple(float(value) for value in embedding),
            input_tokens=input_tokens,
            model_id=self.model_id,
            dimensions=self.dimensions,
            latency_ms=latency_ms,
        )
        logger.info(
            "Bedrock embedding generated: model_id=%s dimensions=%s "
            "input_tokens=%s latency_ms=%s",
            result.model_id,
            result.dimensions,
            result.input_tokens,
            result.latency_ms,
        )
        return result

    def embed_many(self, texts: Sequence[str]) -> tuple[EmbeddingResult, ...]:
        """Embed inputs sequentially; one failed input stops the batch without retries."""
        for text in texts:
            self._validate_text(text)
        return tuple(self.embed(text) for text in texts)

    @staticmethod
    def _validate_text(text: str) -> None:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Embedding input must be a non-empty string.")
