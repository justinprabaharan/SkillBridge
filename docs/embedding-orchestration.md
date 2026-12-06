# Embedding orchestration

`backend/app/embedding_service.py` coordinates embeddings for chunks produced by
the existing ingestion pipeline. It validates the full batch before requesting
vectors and returns chunk IDs, document version, model and preprocessing
metadata, token counts, timestamps, and processing status. It does not persist
vectors or change document upload responses.

Live execution is disabled by default. To construct the live orchestrator,
explicitly set `EMBEDDING_LIVE_EXECUTION_ENABLED=true`. Each operation is
limited by `EMBEDDING_MAX_CHUNKS_PER_OPERATION` (default 20); each chunk is one
provider request and there are no retries or mock fallbacks.

Set `AWS_REGION` and provide AWS credentials through the normal AWS credential
chain when explicitly enabling live execution.

Stage 3A adds a separate PostgreSQL persistence boundary for documents,
document versions, chunks, embeddings, and embedding operations. It remains
callable independently of the upload endpoints, so live embedding requests are
not coupled to synchronous ingestion.

Configure `DATABASE_URL` for PostgreSQL. Migrations are in
`backend/migrations` and use Alembic. Live AWS execution remains disabled by
default.

`EmbeddingOrchestrationService.embed_query` embeds one retrieval query with the
same model, dimensions and validation as chunks (one request, no retries). With
`RETRIEVAL_MODE=hybrid`, upload embeds the saved document's chunks and chat
embeds each question; see [rag.md](rag.md).
