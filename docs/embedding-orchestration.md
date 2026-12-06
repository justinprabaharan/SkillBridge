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

Configure `DATABASE_URL` for PostgreSQL. Migrations are in
`backend/migrations` and use Alembic. Live AWS execution remains disabled by
default.

`EmbeddingOrchestrationService.embed_query` embeds one retrieval query with the
same model, dimensions and validation as chunks (one request, no retries). With
`RETRIEVAL_MODE=hybrid`, chat embeds each question. Vector-only candidates are
not sent to generation until relevance is calibrated; see [rag.md](rag.md).
