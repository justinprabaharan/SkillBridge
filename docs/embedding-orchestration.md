# Embedding orchestration

`backend/app/embedding_service.py` coordinates embeddings for chunks produced by
the existing ingestion pipeline. It validates the full batch before requesting
vectors and returns chunk IDs, document version, model and preprocessing
metadata, token counts, timestamps, and processing status. Persistence is
handled by the separate PostgreSQL repository.

Live execution is disabled by default. To construct the live orchestrator,
explicitly set `EMBEDDING_LIVE_EXECUTION_ENABLED=true`. Each operation is
limited by `EMBEDDING_MAX_CHUNKS_PER_OPERATION` (default 20); each chunk is one
provider request and there are no retries or mock fallbacks.

Set `AWS_REGION` and provide AWS credentials through the normal AWS credential
chain when explicitly enabling live execution.

In hybrid mode, upload persists the document first and then embeds its chunks.
The upload response includes an `indexing` status; a failure does not discard
the uploaded document. Use `GET /api/documents/{id}/indexing` to inspect the
status and `POST /api/documents/{id}/indexing/retry` to retry an owned document.
Compatible embeddings are reused, so retries do not repeat successful chunk
requests. Embedding still runs synchronously with upload or retry.

Concurrent indexing of the same owner, document version, model and preprocessing
scope is rejected. Upload reports that indexing is already running without
failing the upload, and the retry endpoint returns HTTP 409. Different owners,
document versions, models or preprocessing versions are not blocked.

Every started operation is finalized on a best-effort basis. A persistence or
finalization error is logged and never replaces the original provider or
persistence exception. If the database is unavailable while the operation is
being finalized, the operation row can remain `running`; there is no background
reaper or in-process retry. The next successful `process_embeddings` for the same
owner, document version, model and preprocessing scope acquires the advisory
lock, marks stale `running` rows failed (`embedding operation interrupted`),
starts a new operation and reuses every vector that was already persisted.
Vectors that were not persisted are requested from the provider again, so retries
avoid duplicate provider work only for vectors that reached the database.
Vectors returned before a provider failure are retained only when partial
persistence succeeds. Persisted failure statuses distinguish provider failures
(`embedding generation failed`), rejected input (`embedding input rejected`) and
persistence failures (`embedding persistence failed`); the indexing status is
retryable for the provider and persistence failures.

The advisory lock is PostgreSQL session-level and is held on a dedicated
connection. It is released on normal and exception exit, and the connection is
invalidated if release fails so a lock cannot be returned to the pool. A lost
lock connection can still release the lock while provider work continues; without
a heartbeat, another process could then start an equivalent operation.

Configure `DATABASE_URL` for PostgreSQL. Migrations are in
`backend/migrations` and use Alembic. Live AWS execution remains disabled by
default.

`EmbeddingOrchestrationService.embed_query` embeds one retrieval query with the
same model, dimensions and validation as chunks (one request, no retries). With
`RETRIEVAL_MODE=hybrid`, chat embeds each question. Vector-only candidates can
reach generation only when their cosine distance is below the calibrated 0.75
ceiling; see [rag.md](rag.md).
