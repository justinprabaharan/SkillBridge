# Retrieval and grounded chat

Chat retrieves evidence from the two selected documents and sends it to the LLM provider as data. Two retrieval modes exist. `RETRIEVAL_MODE=lexical` (default) is the original BM25 ranking. `RETRIEVAL_MODE=hybrid` fuses BM25 with pgvector similarity search. Hybrid mode requires `DOCUMENT_STORE=postgres` and `EMBEDDING_LIVE_EXECUTION_ENABLED=true`; settings validation rejects other combinations.

## Status

| Capability | State |
| --- | --- |
| BM25 retrieval | Implemented, offline tested |
| Query embedding (`embed_query`) | Implemented, offline tested |
| Upload-time chunk embedding and persistence | Implemented, offline and PostgreSQL integration tested |
| pgvector cosine search in SQL | Implemented, PostgreSQL integration tested |
| Hybrid fusion (RRF) and lexical evidence gate | Implemented, offline and PostgreSQL integration tested |
| Structured chat output and source-ID validation | Implemented, offline tested |
| Indexing status and owner-scoped retry API | Implemented, offline tested |
| Live Titan embeddings and live grounded chat | Pilot runner implemented; **not run** (the AWS session had expired) |
| ANN index (HNSW/IVFFlat) | Deferred |
| Embedding backfill and re-embedding after a model change | Deferred |
| Calibrated vector-only relevance threshold | Deferred; vector-only candidates abstain |
| Production readiness | Not claimed |

## Embedding contract

- Model `amazon.titan-embed-text-v2:0`, 1024 dimensions, `normalize=true`, one request per chunk or query, no retries.
- Chunks are embedded as raw chunk text (`raw_chunk_text_v1`). The query is embedded as raw question text with the same model.
- Each row in `embeddings` stores `embedding_model_id`, `embedding_dimensions`, `preprocessing_version` and the `vector(1024)`. A chunk can hold one embedding per (model, preprocessing version).
- Search only considers rows that match the active model, preprocessing version and query dimension, and whose vector is non-zero. Chunks without such a row are counted as `unembedded_chunks`. Vectors from different models are never compared. Changing the model therefore requires re-embedding; until then those chunks count as unembedded.
- With `RETRIEVAL_MODE=hybrid`, upload embeds the new document's chunks after the document is saved. If embedding fails or the document has more chunks than `EMBEDDING_MAX_CHUNKS_PER_OPERATION` (default 20), the upload still succeeds and reports its indexing state. `GET /api/documents/{id}/indexing` returns the current state; `POST /api/documents/{id}/indexing/retry` retries that owner's document. Retries reuse compatible embeddings. There is no batch backfill endpoint.

## PostgreSQL and pgvector

Migration `001_stage3a` creates the `vector` extension and the `documents`, `document_versions`, `document_chunks`, `embeddings` and `embedding_operations` tables. No new migration was needed for retrieval. Apply it from `backend` with `alembic upgrade head`; running it again is a no-op.

Vector search is exact (no ANN index). Every query is filtered to one owner, one document and its current version, so it scans tens of rows, not the whole table. On synthetic data with 100 documents and 5,000 embeddings, the plan for one document used `ix_embeddings_version_model`, read 50 rows and ran in about 1.6 ms. HNSW with such selective filters can return fewer than `top_k` rows, so add one only when a single filtered scan grows to thousands of chunks, and then test `hnsw.iterative_scan`.

The distance is cosine (`<=>`), which matches normalized Titan vectors. The query is parameterized, filters `d.owner_id`, `d.status = 'active'` and `dv.is_current` in SQL, and orders by distance, then document id and chunk index so ties are stable.

## Hybrid ranking

For each selected document, per question:

1. Embed the question once. If this fails, chat returns 503 `Retrieval is unavailable.`; it does not fall back to BM25.
2. Take up to 10 BM25 candidates, skipped when the question has no searchable terms (BM25 would otherwise return unranked leading chunks).
3. Take the 10 nearest chunks by cosine distance.
4. Fuse with Reciprocal Rank Fusion: `score = sum(1 / (60 + rank))` over the lists that contain the chunk. A chunk found by both lists appears once.
5. Sort by score, then chunk sequence, then chunk id. Only chunks also returned by BM25 may become answer evidence; vector-only candidates are excluded until relevance is calibrated. Keep the top 3 eligible chunks per document.

RRF needs no score calibration between BM25 scores and distances, and it is deterministic. The constant 60 is the value from the original RRF paper; it has not been tuned on this project's data. Vector candidates can re-rank lexically supported chunks but cannot independently reach generation.

## Ownership and versions

Both retrieval paths read only active documents' current versions for the requesting owner and the selected document ids. Stale versions, deleted documents and other owners' documents are excluded in SQL. The chat route also re-checks document and analysis versions after retrieval and rejects stale analyses with 409.

## Grounded response

`POST /api/chat` returns `evidence` (the retrieved chunks with document, filename, page, section and chunk id), `cited_chunk_ids`, and, in hybrid mode, `retrieval`:

```json
{"mode": "hybrid", "lexical_candidates": 1, "vector_candidates": 2,
 "unembedded_chunks": 0, "degraded": false, "insufficient_evidence": false,
 "relevance_status": "relevant"}
```

`relevance_status` is `relevant` when lexical evidence exists, `uncertain` when only vector results or unembedded chunks might be relevant, and `none` when no candidate or embedding gap exists. `insufficient_evidence` is true only for `none`. The API abstains without calling the generation provider for both `uncertain` and `none`; only `relevant` evidence is passed to generation. With `RETRIEVAL_MODE=lexical` the response has `"retrieval": null`.

Chat and analysis prompts are centralized and versioned in `backend/app/prompts.py`. Chat output must match a strict Pydantic schema; every claim cites retrieved chunk IDs, and the service rejects citations that are not in the retrieved evidence. The system prompt labels excerpts and the question as untrusted data and forbids following instructions inside retrieved passages. The excerpts are passed as a JSON field separate from the instructions. IDs are checked for membership; this does not prove a claim is semantically entailed by its source.

The question is capped at 2,000 characters, and retrieval sends at most three excerpts per selected document. The provider timeout and output-token limit are configured by `BEDROCK_TIMEOUT_SECONDS` and `BEDROCK_MAX_OUTPUT_TOKENS`. The default model response budget is 4,096 tokens; actual cost depends on model, region, and observed usage. Provider logs include request ID, model ID, latency, token counts, and outcome, but never prompt text.

## Structured analysis output

Earlier live runs returned HTTP 502 for analysis. The recorded diagnosis was Markdown-fenced JSON, a 1,024-token output cap and evidence quotes that did not match the resume exactly. The code now extracts a single JSON object from a fence, defaults to 4,096 output tokens and temperature 0, and addresses evidence by chunk id and chunk-local offsets. Schema validation, `extra="forbid"` and evidence checks are unchanged. Tests cover valid, fenced, malformed, truncated, empty, missing-field and unexpected-field output, and provider errors. These fixes have not been re-run against live Bedrock in this milestone.

## Commands

Offline (from `backend`; no network):

```text
python -m pytest
python -m ruff check .
python -m scripts.evaluate_retrieval
```

PostgreSQL integration. Start a disposable pgvector container bound to loopback, then point the tests at it. The test guard accepts only `127.0.0.1:5434/skillbridge_test` and `127.0.0.1:5435/skillbridge_rag_test`.

```text
docker run -d --name skillbridge-rag-test -e POSTGRES_USER=skillbridge_rag_test_user -e POSTGRES_PASSWORD=<password> -e POSTGRES_DB=skillbridge_rag_test -p 127.0.0.1:5435:5432 pgvector/pgvector:0.8.7-pg17-trixie
```

PowerShell:

```text
$env:POSTGRES_INTEGRATION_TEST_ENABLED = "true"
$env:POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS = "true"
$env:POSTGRES_INTEGRATION_TEST_DATABASE_URL = "postgresql+psycopg://skillbridge_rag_test_user:<password>@127.0.0.1:5435/skillbridge_rag_test"
python -m pytest tests/test_postgres_integration.py tests/test_postgres_retrieval.py
```

bash:

```text
export POSTGRES_INTEGRATION_TEST_ENABLED=true POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS=true
export POSTGRES_INTEGRATION_TEST_DATABASE_URL='postgresql+psycopg://skillbridge_rag_test_user:<password>@127.0.0.1:5435/skillbridge_rag_test'
python -m pytest tests/test_postgres_integration.py tests/test_postgres_retrieval.py
```

The tests create data under unique owner ids and delete only those rows. The migration downgrade test runs in a temporary schema that it creates and drops.

## Live Bedrock pilot

`backend/scripts/run_rag_pilot.py` runs one synthetic resume and job through upload, embedding, analysis and four chat questions against the dedicated database. It plans 13 requests (4 chunk embeddings, 1 analysis, 4 query embeddings, 4 chat calls) under a hard ceiling of 20. A ledger counts every request, including failures, before it is made. Each provider uses one SDK attempt. It is a dry run unless `--execute-live` is passed, accepts only the 5435 database, and uses `amazon.nova-lite-v1:0` and `amazon.titan-embed-text-v2:0` in `ap-southeast-2`. Live execution is enabled only inside that process; the application default stays `LLM_PROVIDER=mock`. The run scopes shared settings, the provider and the provider instrumentation to that run and restores them on success or failure, so repeated runs do not stack ledger wrappers.

```text
python -m scripts.run_rag_pilot --execute-live --ledger pilot-ledger.json
```

Pricing assumptions: Nova Lite US$0.063 per million input tokens and US$0.252 per million output tokens (as recorded in [evaluation.md](evaluation.md)); Titan Text Embeddings V2 about US$0.02 per million input tokens (public list price, not re-verified). The report estimates cost from observed token counts and marks usage incomplete when a request fails or token counts are missing; it does not treat unknown usage as zero.

Status: the pilot was **not run** because the `skillbridge-dev` AWS session had expired and could not be renewed non-interactively. No live Bedrock request was made in this milestone.

## Evaluation

See [evaluation.md](evaluation.md) for the retrieval and structured-chat datasets, metrics and results. Run `python -m scripts.evaluate_chat` from `backend` for five deterministic synthetic contract cases. These cases test application validation and prompt framing, not live model quality.

## Known limitations

- Vector-only results are withheld until a relevance threshold is calibrated; this can reduce recall for semantic-only questions.
- Lexical overlap can still be irrelevant to the asked claim. The offline set includes an unsupported employment question that exposes an AWS passage based on "Amazon"; the evidence exposure rate is a retrieval proxy, not a measured model false-answer rate.
- Documents that fail to embed can be retried individually; there is no batch backfill or re-embedding job.
- Embedding is synchronous with upload and costs one request per chunk.
- Analyses and version counters remain process-local.
- The retrieval evaluation uses hand-assigned vectors and measures fusion behaviour, not real embedding quality.
- Live Bedrock embeddings, grounded chat quality and the structured-output fixes are not verified live.
