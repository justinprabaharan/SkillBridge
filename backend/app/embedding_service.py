from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite
from time import perf_counter_ns
from typing import Literal
from uuid import uuid4

from .config import Settings
from .embeddings import (
    EmbeddingProvider,
    EmbeddingProviderError,
    EmbeddingResult,
    TitanTextEmbeddingsV2Provider,
)
from .ingestion import ChunkingConfig
from .models import Chunk

logger = logging.getLogger(__name__)
EMBEDDING_PREPROCESSING_VERSION = "raw_chunk_text_v1"


class EmbeddingInputError(ValueError):
    """The supplied chunks or operation metadata are invalid."""


class EmbeddingExecutionDisabledError(RuntimeError):
    """Live embedding execution was not explicitly enabled."""


class EmbeddingOperationError(RuntimeError):
    """An embedding operation failed, including safe partial-progress metrics."""

    def __init__(
        self,
        message: str,
        *,
        operation_id: str,
        requests_made: int,
        input_tokens: int,
        partial_embeddings: tuple[EmbeddedChunk, ...] = (),
    ) -> None:
        super().__init__(message)
        self.operation_id = operation_id
        self.requests_made = requests_made
        self.input_tokens = input_tokens
        self.partial_embeddings = partial_embeddings
        self.processing_status: Literal["failed"] = "failed"


class _EmbeddingOutputError(ValueError):
    pass


@dataclass(frozen=True)
class EmbeddedChunk:
    document_id: str
    document_version: int
    chunk_id: str
    chunk_index: int
    embedding: tuple[float, ...]
    model_id: str
    dimensions: int
    chunking_config: ChunkingConfig
    preprocessing_version: str
    input_tokens: int
    generated_at: datetime
    processing_status: Literal["succeeded"] = "succeeded"


@dataclass(frozen=True)
class EmbeddingBatchResult:
    operation_id: str
    document_id: str
    document_version: int
    embeddings: tuple[EmbeddedChunk, ...]
    model_id: str
    dimensions: int
    chunking_config: ChunkingConfig
    preprocessing_version: str
    requests_made: int
    input_tokens: int
    latency_ms: int
    generated_at: datetime
    processing_status: Literal["succeeded"] = "succeeded"


class EmbeddingOrchestrationService:
    def __init__(
        self,
        provider: EmbeddingProvider,
        *,
        model_id: str,
        dimensions: int,
        max_chunks_per_operation: int,
        chunking_config: ChunkingConfig,
        preprocessing_version: str = EMBEDDING_PREPROCESSING_VERSION,
    ) -> None:
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("An embedding model ID is required.")
        if type(dimensions) is not int or dimensions < 1:
            raise ValueError("Embedding dimensions must be a positive integer.")
        if type(max_chunks_per_operation) is not int or max_chunks_per_operation < 1:
            raise ValueError("The maximum chunks per operation must be positive.")
        if (
            not isinstance(preprocessing_version, str)
            or not preprocessing_version.strip()
        ):
            raise ValueError("An embedding preprocessing version is required.")
        self.provider = provider
        self.model_id = model_id
        self.dimensions = dimensions
        self.max_chunks_per_operation = max_chunks_per_operation
        self.chunking_config = chunking_config
        self.preprocessing_version = preprocessing_version

    def embed_chunks(
        self,
        chunks: Sequence[Chunk],
        *,
        document_version: int,
    ) -> EmbeddingBatchResult:
        operation_id = str(uuid4())
        batch, document_id = self._validate_batch(chunks, document_version)
        started_ns = perf_counter_ns()
        requests_made = 0
        input_tokens = 0
        embedded_chunks: list[EmbeddedChunk] = []

        for chunk in batch:
            requests_made += 1
            try:
                result = self.provider.embed(chunk.text)
            except EmbeddingProviderError as exc:
                self._log_failure(
                    operation_id,
                    requests_made,
                    input_tokens,
                    started_ns,
                )
                raise EmbeddingOperationError(
                    str(exc),
                    operation_id=operation_id,
                    requests_made=requests_made,
                    input_tokens=input_tokens,
                    partial_embeddings=tuple(embedded_chunks),
                ) from None

            try:
                vector = self._validate_result(result)
            except _EmbeddingOutputError as exc:
                self._log_failure(
                    operation_id,
                    requests_made,
                    input_tokens,
                    started_ns,
                )
                raise EmbeddingOperationError(
                    str(exc),
                    operation_id=operation_id,
                    requests_made=requests_made,
                    input_tokens=input_tokens,
                    partial_embeddings=tuple(embedded_chunks),
                ) from None
            input_tokens += result.input_tokens
            embedded_chunks.append(
                EmbeddedChunk(
                    document_id=document_id,
                    document_version=document_version,
                    chunk_id=chunk.id,
                    chunk_index=chunk.chunk_sequence - 1,
                    embedding=vector,
                    model_id=self.model_id,
                    dimensions=self.dimensions,
                    chunking_config=self.chunking_config,
                    preprocessing_version=self.preprocessing_version,
                    input_tokens=result.input_tokens,
                    generated_at=datetime.now(UTC),
                )
            )

        generated_at = datetime.now(UTC)
        latency_ms = max(0, (perf_counter_ns() - started_ns) // 1_000_000)
        logger.info(
            "Embedding operation completed",
            extra={
                "operation_id": operation_id,
                "model_id": self.model_id,
                "dimensions": self.dimensions,
                "requests_made": requests_made,
                "input_tokens": input_tokens,
                "latency_ms": latency_ms,
                "outcome": "succeeded",
            },
        )
        return EmbeddingBatchResult(
            operation_id=operation_id,
            document_id=document_id,
            document_version=document_version,
            embeddings=tuple(embedded_chunks),
            model_id=self.model_id,
            dimensions=self.dimensions,
            chunking_config=self.chunking_config,
            preprocessing_version=self.preprocessing_version,
            requests_made=requests_made,
            input_tokens=input_tokens,
            latency_ms=latency_ms,
            generated_at=generated_at,
        )

    def embed_query(self, query: str) -> tuple[float, ...]:
        """Embed one retrieval query with the same model and validation as chunks."""
        if not isinstance(query, str) or not query.strip():
            raise EmbeddingInputError("A non-empty query is required.")
        operation_id = str(uuid4())
        started_ns = perf_counter_ns()
        try:
            result = self.provider.embed(query)
            vector = self._validate_result(result)
        except (EmbeddingProviderError, _EmbeddingOutputError) as exc:
            self._log_failure(operation_id, 1, 0, started_ns)
            raise EmbeddingOperationError(
                str(exc),
                operation_id=operation_id,
                requests_made=1,
                input_tokens=0,
            ) from None
        logger.info(
            "Query embedding completed",
            extra={
                "operation_id": operation_id,
                "model_id": self.model_id,
                "dimensions": self.dimensions,
                "requests_made": 1,
                "input_tokens": result.input_tokens,
                "latency_ms": max(0, (perf_counter_ns() - started_ns) // 1_000_000),
                "outcome": "succeeded",
            },
        )
        return vector

    def _validate_batch(
        self,
        chunks: Sequence[Chunk],
        document_version: int,
    ) -> tuple[tuple[Chunk, ...], str]:
        if not isinstance(chunks, Sequence) or isinstance(chunks, (str, bytes)):
            raise EmbeddingInputError("Chunks must be a sequence.")
        batch = tuple(chunks)
        if not batch:
            raise EmbeddingInputError("At least one chunk is required.")
        if len(batch) > self.max_chunks_per_operation:
            raise EmbeddingInputError(
                "Chunk batch exceeds the configured per-operation limit."
            )
        if type(document_version) is not int or document_version < 0:
            raise EmbeddingInputError(
                "Document version must be a non-negative integer."
            )

        first = batch[0]
        if not isinstance(first, Chunk):
            raise EmbeddingInputError("Every item must be a document chunk.")
        document_id = first.document_id
        owner_id = first.owner_id
        if not isinstance(document_id, str) or not document_id.strip():
            raise EmbeddingInputError("Chunks must have a document ID.")
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise EmbeddingInputError("Chunks must have an owner ID.")

        chunk_ids: set[str] = set()
        sequences: set[int] = set()
        for chunk in batch:
            if not isinstance(chunk, Chunk):
                raise EmbeddingInputError("Every item must be a document chunk.")
            if (
                not isinstance(chunk.text, str)
                or not chunk.text.strip()
                or chunk.document_id != document_id
                or chunk.owner_id != owner_id
                or not isinstance(chunk.id, str)
                or not chunk.id.strip()
                or type(chunk.chunk_sequence) is not int
                or chunk.chunk_sequence < 1
                or chunk.chunker_version != self.chunking_config.chunker_version
                or chunk.counting_strategy != self.chunking_config.counting_strategy
            ):
                raise EmbeddingInputError(
                    "Chunks must contain valid text and consistent document and chunking metadata."
                )
            if chunk.id in chunk_ids or chunk.chunk_sequence in sequences:
                raise EmbeddingInputError(
                    "Chunk IDs and sequence numbers must be unique."
                )
            chunk_ids.add(chunk.id)
            sequences.add(chunk.chunk_sequence)
        return batch, document_id

    def _validate_result(self, result: EmbeddingResult) -> tuple[float, ...]:
        if (
            not isinstance(result, EmbeddingResult)
            or result.model_id != self.model_id
            or type(result.dimensions) is not int
            or result.dimensions != self.dimensions
            or type(result.input_tokens) is not int
            or result.input_tokens < 1
            or type(result.latency_ms) is not int
            or result.latency_ms < 0
            or not isinstance(result.embedding, tuple)
            or len(result.embedding) != self.dimensions
        ):
            raise _EmbeddingOutputError(
                "Embedding provider returned incompatible metadata or vector dimensions."
            )
        values: list[float] = []
        for value in result.embedding:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise _EmbeddingOutputError(
                    "Embedding provider returned an invalid vector."
                )
            try:
                numeric_value = float(value)
            except (OverflowError, ValueError):
                numeric_value = float("nan")
            if not isfinite(numeric_value):
                raise _EmbeddingOutputError(
                    "Embedding provider returned an invalid vector."
                )
            values.append(numeric_value)
        return tuple(values)

    def _log_failure(
        self,
        operation_id: str,
        requests_made: int,
        input_tokens: int,
        started_ns: int,
    ) -> None:
        logger.warning(
            "Embedding operation failed",
            extra={
                "operation_id": operation_id,
                "model_id": self.model_id,
                "requests_made": requests_made,
                "input_tokens": input_tokens,
                "latency_ms": max(0, (perf_counter_ns() - started_ns) // 1_000_000),
                "outcome": "failed",
            },
        )


def build_embedding_orchestrator(settings: Settings) -> EmbeddingOrchestrationService:
    if not settings.embedding_live_execution_enabled:
        raise EmbeddingExecutionDisabledError(
            "Live embeddings are disabled; explicitly enable embedding live execution."
        )
    provider = TitanTextEmbeddingsV2Provider(settings)
    chunking_config = ChunkingConfig(
        target_size=settings.chunk_target_size,
        overlap=settings.chunk_overlap,
        max_size=settings.chunk_max_size,
        min_size=settings.chunk_min_size,
        max_characters=settings.chunk_max_characters,
        chunker_version=settings.chunker_version,
    )
    return EmbeddingOrchestrationService(
        provider,
        model_id=settings.embedding_model_id,
        dimensions=settings.embedding_dimensions,
        max_chunks_per_operation=settings.embedding_max_chunks_per_operation,
        chunking_config=chunking_config,
    )
