# Interview Technical Walkthrough

This walkthrough explains the implementation as it exists in the repository.
Every claim below is derived from the source tree or from checks executed on
2026-12-15. It does not claim production readiness, general model accuracy, or
live provider results from this pass.

## 1. System overview

SkillBridge AI is a full-stack resume-to-job analysis assistant. A user uploads
one resume and one or more job descriptions, selects one job, and asks for a
structured comparison. The API extracts requirements from the job, checks them
against resume evidence, classifies each requirement as full, partial, or
missing, and computes the alignment score in Python. Grounded chat then answers
questions using only evidence from the selected resume and job.

```mermaid
flowchart LR
    U[React + Vite SPA] -->|JSON over /api| A[FastAPI routes]
    A --> AUTH[OIDC/JWT identity]
    A --> ING[Ingestion and chunking]
    A --> ANA[Analysis orchestration]
    A --> CHAT[Grounded chat]
    A --> RATE[Redis rate limiter]
    ANA --> LLM[Provider boundary]
    CHAT --> LLM
    LLM --> MOCK[Mock provider]
    LLM --> BR[Amazon Bedrock: Nova Lite]
    A --> CAT[Document catalog]
    CAT --> MEM[In-memory chunks]
    CAT --> PG[(PostgreSQL)]
    RET[BM25 or Hybrid retriever] --> CAT
    RET --> EMB[Titan embeddings]
    EMB --> PG
    CAT --> STATE[Analysis state repository]
    STATE --> PG
    A --> OIDC[OIDC issuer JWKS]
```

### Chosen design

- **Layered FastAPI backend:** routes in `backend/app/main.py`; settings in
  `config.py`; ingestion in `ingestion.py`; analysis in `analysis.py`; scoring in
  `scoring.py`; retrieval in `retrieval.py`; chat in `chat.py`; provider boundary
  in `providers.py` and `embeddings.py`; persistence in `catalog.py`,
  `persistence.py`, and `analysis_state.py`; security in `auth.py`,
  `identity.py`, `security.py`, and `ratelimit.py`.
- **Small protocol boundaries:** `DocumentCatalog`, `Retriever`, `LLMProvider`,
  and `EmbeddingProvider` protocols allow deterministic fakes in tests without
  mocking the whole application.
- **Deterministic orchestration, not an autonomous agent:** the application
  calls the model for parsing/classification and grounded text, but scoring,
  validation, citation checks, and abstention are Python logic.

### Alternatives considered

| Alternative | Why not chosen |
| --- | --- |
| LangChain/LangGraph agent framework | The workflow is a bounded request/response pipeline, not open-ended planning. Direct code is easier to test, audit, and explain. |
| Single mega-prompt returning score and answer | Score would not be auditable or reproducible; citations could not be validated against stored chunks. |
| Frontend-only validation | Model output and authorization are untrusted; all critical checks run server-side. |

### Trade-offs and scale

Direct orchestration keeps behavior inspectable but means synchronous requests
block on model calls. At larger scale the same service functions can move behind
a job queue, with upload embedding and analysis run by workers. The provider and
storage protocols already isolate those boundaries.

## 2. Request lifecycle

Example: `POST /api/analysis/{job_id}?resume_id={resume_id}`.

1. CORS and request-size middleware run. `harden_responses` rejects invalid or
   oversized `Content-Length` and adds security headers.
2. Rate-limit dependency identifies the caller (verified subject or client IP)
   and runs an atomic store check. It returns `429` with `Retry-After` or `503`
   when the store fails closed.
3. Identity dependency resolves the owner. A supplied bearer token is always
   verified; otherwise development identity is allowed only in development/test
   from direct loopback.
4. Route loads the owned job and resume, checks document types, and snapshots
   each document's version ID and revision.
5. In mock mode, `lexical_preview` builds a literal comparison with no score. In
   AI mode, `analyze_documents` calls the provider, validates the structured
   output, resolves evidence against resume chunks, and computes the weighted
   score in Python.
6. Under the state lock, the route re-checks that documents did not change,
   assigns a `generation_id`, and saves the analysis bound to both document
   versions.
7. Provider or output failures become sanitized `502`; stale state becomes
   `409`; none of these paths falls back to mock.

## 3. Authentication and owner isolation

- **Identity source:** `app/identity.py`. `Authorization: Bearer <token>` is
  verified by `OIDCVerifier` in `app/auth.py`; the owner is the verified `sub`
  claim. The `X-Development-User` seam is accepted only when
  `ENVIRONMENT` is `development` or `test`, `DEVELOPMENT_IDENTITY_ENABLED=true`,
  the peer is loopback, and no forwarding headers are present.
- **Token validation:** algorithm allowlist (RS256/ES256 by default), asymmetric
  key types only, JWKS fetch over HTTPS with TTL cache and throttled key-rotation
  refresh, signature verification, issuer, expiry/not-before/issued-at with
  leeway, required claims. Generic OIDC checks `aud`; Cognito mode checks
  `client_id` and requires `token_use=access` so ID tokens cannot be used as API
  tokens. `none` and `HS*` algorithms are rejected in verification and production
  settings.
- **Production fail-closed:** `validate_production_settings` rejects startup in
  production without a live provider, PostgreSQL, Redis, positive rate limits,
  disabled development identity, HTTPS OIDC issuer/JWKS, and an explicit HTTPS
  CORS allowlist.
- **Owner isolation:** every route derives `owner_id` from `get_current_owner_id`.
  Memory catalog access compares `owner_id`; PostgreSQL queries filter by
  `d.owner_id = :owner_id` plus active status and current document version.
  Cross-owner, unknown, and wrong-type IDs return the same non-enumerating `404`.
  Retrieval also re-checks chunk owner/document/type in Python after the catalog
  query (`_chunk_is_in_scope`).
- **Chat binding:** the server compares the submitted analysis with the stored
  analysis and the current document versions. Mismatches return `409`.

### Why this design

Standards-based OIDC removes password storage and custom login code. Owner
filtering in SQL plus a defense-in-depth Python check prevents cross-tenant
leakage even if a catalog query is wrong. The development seam keeps local demos
credential-free without creating a production backdoor.

### Trade-offs and scale

JWKS verification is fast after cache warm-up. At larger scale, multiple
instances share JWKS caching per process; a shared cache is optional. If a real
tenant model is added, queries would add an organization/tenant scope alongside
the user owner.

## 4. Document ingestion

- **Upload limits:** extension allowlist (`.pdf`, `.docx`, `.txt`), per-file byte
  limit, request-size middleware limit, PDF page limit, DOCX archive entry,
  per-entry, and expanded-size limits, extracted-character limit, strict UTF-8
  decoding, and non-empty check.
- **Filename safety:** backslashes are normalized and only `Path(...).name` is
  stored, so path traversal components are discarded. Files are processed from
  memory in this implementation; no user-controlled filesystem path is written.
- **Extraction and chunking:** PDFs are read with PyMuPDF in reading order; DOCX
  paragraphs and tables are traversed in order; TXT headings are detected. Text
  is normalized and split by the structure-aware recursive chunker
  (`chunker_version=structure-recursive-v1`) with page, section, block type,
  table metadata, sequence, and source offsets.
- **Consistency:** the document is validated and chunked before any catalog
  write. If extraction fails, no document record exists. In PostgreSQL mode,
  document/version/chunk writes are transactional. Replacing a document
  invalidates dependent analyses.
- **Indexing:** when hybrid mode is configured, upload-time embedding runs
  through `EmbeddingOrchestrationService` with a per-operation chunk cap (default
  20), compatible-embedding reuse, operation status tracking, and owner-scoped
  retry. A partial embedding failure marks indexing partial/failed rather than
  pretending the document is fully indexed.

### Trade-offs and scale

Synchronous one-request-per-chunk embedding is simple and has clear failure
semantics, but it is slow for large corpora and holds the upload request. At
scale: a queue, batched embedding, idempotent backfill, and re-embedding job for
model-version changes.

## 5. Hybrid retrieval and RRF

- **Default lexical mode:** BM25 over chunks scoped to the selected documents and
  owner. It is deterministic and requires no network or embedding service.
- **Hybrid mode:** requires `DOCUMENT_STORE=postgres`,
  `EMBEDDING_LIVE_EXECUTION_ENABLED=true`, and `RETRIEVAL_MODE=hybrid`; settings
  validation rejects incomplete combinations.
- **Per-document candidate pools:** up to 10 lexical candidates and 10 vector
  candidates per selected document.
- **Vector gate:** lexical candidates are always eligible. A vector-only
  candidate is admitted only when cosine distance is finite and below `0.75`, a
  value calibrated on historical live Titan distances (`VECTOR_ONLY_DISTANCE_CEILING`).
- **RRF:** each list contributes `1 / (60 + rank)` to its chunk; duplicate chunks
  are merged and sorted by fused score, with exact ties preferring lexical chunks
  then document order (`reciprocal_rank_fusion`). RRF avoids calibrating BM25
  scores against cosine distances.
- **Degradation visibility:** the response includes a retrieval summary with
  lexical/vector candidate counts, unembedded chunks, degraded flag, and
  relevance status. If no evidence reaches generation, `finalize_retrieval_summary`
  marks relevance uncertain or none rather than falsely claiming relevance.
- **No silent fallback:** query-embedding failure raises
  `RetrievalUnavailableError`, mapped to a sanitized `503`.

### Alternatives considered

Vector-only retrieval adds synonym recall but has a threshold problem and can
return topically similar non-supporting passages. Exact pgvector search is used
instead of an ANN index because filtered scans are small at this scale; an ANN
index may return fewer than `top_k` under selective owner/document filters and
would need calibration before adoption.

## 6. Embeddings and pgvector

- **Provider:** `TitanTextEmbeddingsV2Provider` calls Bedrock Runtime
  `invoke_model` with `amazon.titan-embed-text-v2:0`, supports 256/512/1024
  dimensions (1024 configured), `normalize=true`, one SDK attempt, bounded
  timeouts, strict response validation, and sanitized error mapping.
- **Storage:** PostgreSQL `embeddings` table with model ID, dimensions,
  preprocessing version, chunk/version foreign keys, and a pgvector `Vector`
  column. Cosine distance uses the pgvector operator through SQLAlchemy.
- **Eligibility:** only embeddings matching the active model,
  preprocessing version, and dimensions with non-zero norm are considered usable
  by vector search. Zero vectors are excluded.
- **Preprocessing version** is stored with embeddings so a change in input
  preparation cannot silently mix incompatible vectors.

### Trade-offs and scale

Exact vector scans are predictable and accurate but scale with chunk count. At
larger scale: HNSW/IVFFlat indexes (tested with owner/document filtering),
partitioning, and re-embedding migrations. Storing embeddings in the same
database as documents keeps transactionality and owner filtering simple.

## 7. LLM generation and structured output validation

- **Provider boundary:** `LLMProvider.generate` returns a `GenerationResult`
  with text, token counts, stop reason, content block types, latency, HTTP
  status, request ID, and model ID. `BedrockProvider` uses the Converse API with
  one attempt, bounded timeout and output tokens, temperature default 0, and
  sanitized error classes. No mock fallback exists on failure.
- **Analysis validation:** model JSON must match
  `ModelAnalysis`/`RequirementAssessment`/`EvidenceReference` strict schemas
  (`extra="forbid"`). Missing assessments cannot carry evidence; non-missing
  assessments require evidence. Quotes and offsets must resolve verbatim against
  canonical resume chunks; invalid chunks, offsets, document IDs, or unsupported
  requirements reject the whole analysis.
- **Scoring:** Python computes `100 * sum(weight * match_value) / sum(weight)`
  with required=2, preferred=1, full=1, partial=0.5, missing=0. The model never
  supplies the numeric score.
- **Chat validation:** `ChatService` validates complete/fenced JSON, stop reason,
  content block types, schema, citations, document scope, anchors, absence
  wording, and absence scope. `text` claims must quote an anchor present in cited
  evidence; resume claims need resume evidence and job claims need job evidence.
- **Bounded repair:** at most one repair call is made for repairable schema,
  citation, or grounding rejections. The repair uses the same evidence and
  re-validates fully. Original and repair failures are logged with request IDs,
  token counts, and latency; repair never bypasses schema or grounding checks.
- **Prompt safety:** prompts are versioned, treat documents as untrusted data,
  and cap chat context (three excerpts per document, 900 characters each,
  question capped at 2,000 characters). Prompt injection is treated as an input
  risk, not eliminated.

### Grounding, citations, and abstention

- Citation validation proves that a cited chunk ID is in the retrieved evidence
  for the claim's document scope and that the claim's anchor appears in the
  quote. It does not prove semantic entailment.
- Absence claims require deterministic search of the complete selected job
  document for the term. The term must be in the server-searched absence scope;
  wording must be "not explicitly listed" style, not definitive absence such as
  "not required". Comparison prose with unverified absence wording is dropped or
  rejected.
- If retrieval returns no evidence, relevance is uncertain, or the model reports
  insufficient evidence, the API returns an explicit abstention answer with no
  citations instead of generating an unsupported answer.
- Contradictory evidence is not automatically resolved into a one-sided
  conclusion by code; existing evaluation notes this as a model-quality
  limitation requiring human review.

## 8. Redis responsibilities

- Redis is used only for distributed rate limiting with an atomic Lua sliding
  window keyed by category and user/IP. It uses the Redis server clock so
  multiple API instances share the same window.
- Categories: upload, analysis, chat, anonymous, and default. Limits are
  configured per minute; zero disables a category, with anonymous fallback
  resolution.
- **Fail closed:** Redis errors raise `RateLimiterUnavailable`, mapped to `503`
  with `Retry-After`. Production startup refuses to run without Redis and
  readiness pings Redis.
- Development can use the in-process sliding window limiter when Redis is not
  configured.

### Trade-offs and scale

Redis gives atomic multi-instance limiting with small operational cost. Redis
persistence (`--appendonly yes` in Compose) keeps keys across restarts, though
rate-limit windows are short-lived. A single Redis instance is not highly
available; a managed Redis with replication is the production step.

## 9. Database design and migrations

- **PostgreSQL with pgvector.** Tables cover documents, document versions,
  document chunks, embeddings, embedding operations, analyses/revisions, and
  Alembic version tracking. Owner, status, version, and unique constraints keep
  current-version reads deterministic and prevent duplicate chunk/version rows.
- **Catalog behavior:** only the active current version is readable. Deleting a
  document cascades related rows in PostgreSQL and invalidates analyses. Memory
  mode mirrors behavior for local demos but is process-local.
- **Migrations:** two Alembic revisions:
  `001_stage3a_persistence.py` (documents, versions, chunks, embeddings) and
  `002_analysis_state.py` (analysis state). `migrations/env.py` selects the
  application `DATABASE_URL` in normal runs and a dedicated integration URL only
  when integration opt-ins are explicitly enabled.
- **Execution model:** migrations run in a one-shot `migrate` Compose service
  before the backend starts; API replicas never migrate on startup. Compose
  `depends_on` uses `service_completed_successfully`.
- **Connection handling:** SQLAlchemy engine uses `pool_pre_ping`, bounded pool
  size/overflow/timeout and recycle. Cleanup disposes the engine on shutdown.

### Trade-offs and scale

Migrations are forward-only currently; there is no automated backup/restore
procedure, which is documented as a production gap. At larger scale, migration
runners must be coordinated per release and backups/restore drills must exist.

## 10. Docker architecture

- **Backend:** two-stage build. The builder installs pinned runtime requirements
  into `/opt/venv`; the runtime copies only the venv, app, migrations, scripts,
  and Alembic config. Runs as UID/GID `10001`, with `STOPSIGNAL SIGTERM`, exec
  form uvicorn so SIGTERM reaches PID 1, read-only root filesystem, tmpfs `/tmp`,
  and `no-new-privileges` in Compose. Dockerfile health check uses `/api/ready`.
  Uvicorn `--no-proxy-headers` is deliberate: client IP resolution trusts only
  `TRUSTED_PROXY_IPS`, preventing spoofed `X-Forwarded-For` from bypassing IP
  rate limits.
- **Frontend:** Node build stage runs `npm ci` and Vite build; runtime uses
  `nginx-unprivileged` on port 8080 as UID 101, with a CSP whose API/OIDC
  origins are injected at build time from public build args (no secrets).
  SPA routing falls back to `index.html`; cache headers differentiate assets.
- **Compose topology:** production-like `docker-compose.yml` runs PostgreSQL 17
  with pgvector, Redis 7, one-shot migrate, backend, frontend, and Caddy edge.
  PostgreSQL and Redis are on an internal network with no published host ports;
  only the proxy exposes 80/443 (TLS). `docker-compose.local.yml` is a
  loopback-only overlay binding backend to `127.0.0.1:8000` and Caddy to
  `127.0.0.1:8080` with mock provider and development identity.
- **Bedrock overlay:** `docker-compose.bedrock.yml` is opt-in, sets
  `LLM_PROVIDER=bedrock`, and mounts a host `.aws` directory read-only. No
  credentials are baked into images or build contexts; `.dockerignore` excludes
  env files, keys, credentials, tests, caches, and Git data.
- **Verified locally:** builds, non-root UIDs, backend health/readiness, frontend
  root and deep link, migration exit 0, PostgreSQL/Redis connectivity, Compose
  health states, and graceful shutdown were executed this pass. Backend image is
  534 MB; frontend 74.1 MB.

### Remaining Docker limitations

- Development identity is loopback-only, so browser calls through Caddy in the
  local stack need OIDC authentication for owner-scoped routes; this is
  intentional security behavior.
- No AWS deployment, load test, digest pinning, SBOM, or image CVE scan.
- Caddy runs as root to bind ports 80/443 in the edge image.

## 11. GitHub Actions pipeline

One workflow, `.github/workflows/ci.yml`, on pull requests and `main` pushes,
with `contents: read` permissions and no `pull_request_target`.

- **Backend:** Ruff, mypy, offline pytest, deterministic evaluation scripts.
- **Backend integration:** pgvector PostgreSQL 17 and Redis service containers,
  Alembic upgrade, full pytest with integration required, and a zero-skip guard.
- **Frontend:** `npm ci`, ESLint, TypeScript type check, node tests, production
  build.
- **Docker:** validates production-like/local/Bedrock Compose configs, builds
  both images, asserts non-root UIDs, smoke tests backend health/readiness and
  frontend SPA deep links, prints logs on failure.
- **Security:** `pip-audit`, `npm audit --audit-level=high`, gitleaks secret scan.

No AWS credentials or secrets are needed; no Bedrock calls are made; no images
are published. Details and local reproduction are in `docs/CI_CD.md`.

## 12. Testing strategy

| Layer | What it proves | What it does not prove |
| --- | --- | --- |
| Offline backend tests (742 passed, 66 skipped) | Deterministic logic: ingestion, chunking, analysis validation, scoring arithmetic, retrieval, RRF, chat citation/grounding rules, abstention, auth/JWT with mock JWKS, owner isolation, upload validation, rate limiting with fakes, provider error mapping | Live model accuracy, real service integration in the offline subset |
| Integration tests (808 passed, 0 skipped with services) | Real PostgreSQL 17/pgvector persistence, migrations up/down/idempotency, owner-filtered SQL and vector search, concurrent indexing locks, real Redis atomic windows and failure behavior | Hosted OIDC, AWS deployment, load/soak behavior |
| Frontend tests (36 passed) | Auth PKCE/token validation logic, Vite loopback binding, API error mapping and response validation | Full browser UI interactions in CI (historical browser evidence exists separately) |
| Deterministic evaluations | Score arithmetic (18 cases), retrieval fixture metrics on hand-assigned vectors, 5 structured chat contract cases | General classification accuracy, semantic entailment, human relevance judgement |
| Historical live evidence | Earlier bounded Bedrock pilot with synthetic data | Not re-run in this pass; not a reproducible offline check |

The tests use mocks only at external boundaries (provider, JWKS, Redis/Lua
behavior in unit tests). Integration tests use real database and Redis services
with deterministic fixtures. No existing fixture, threshold, or assertion was
removed to obtain a green run.

## 13. Limitations and future improvements

- Mock mode is deterministic and explicitly not AI; it shows no score.
- Live model quality, prompt-injection resistance, and semantic entailment are
  not measured. Citation checks prove membership and anchor presence, not truth.
- No hosted OIDC login, AWS deployment, TLS verification, load test, backup
  drill, metrics/tracing, alerting, or cost attribution.
- Synchronous upload/analysis; one embedding request per chunk; exact vector
  scan; forward-only migrations; no image CVE scanner or coverage gate.
- Next steps: human-labelled evaluation set with thresholds, asynchronous
  embedding/backfill and analysis workers, ANN indexing once scans grow, shared
  observability, hosted OIDC and deployment verification, backup/restore and
  load-test evidence.

## 14. Likely panel challenges and truthful answers

1. **"Is this really RAG, or just an LLM call?"** It is scoped hybrid retrieval
   (BM25 plus pgvector cosine fused with RRF) over owner-filtered chunks, with
   retrieved excerpts sent to the chat model, validated citations required for
   each claim, and deterministic abstention. No claim of semantic entailment is
   made.
2. **"How do you stop hallucinated citations?"** Only retrieved chunk IDs are
   accepted; claims must cite evidence in their document scope with an anchor
   present in the quote; absence claims require full-document deterministic
   search; provider/schema/citation failures return sanitized errors and never
   fall back to mock. Repair is one bounded attempt and re-validates everything.
3. **"How is multi-user isolation enforced?"** The owner comes from a verified
   OIDC `sub`; every query is owner-filtered in SQL and re-checked in retrieval;
   cross-owner IDs return non-enumerating 404; chat is bound to stored analysis
   and document versions. Development identity is loopback-only and disabled in
   production.
4. **"What did you actually test?"** 742 backend tests offline (66 opt-in
   integration tests skipped), 808 backend tests with real PostgreSQL 17/pgvector
   and Redis and zero skips, 36 frontend tests, Ruff/mypy/ESLint/TypeScript
   clean, deterministic evaluation scripts, and Docker runtime checks executed
   this pass. Historical live Bedrock output is labelled historical and was not
   re-run.
5. **"What would you change for production?"** Hosted OIDC verification, managed
   AWS deployment with secrets and backups, human-labelled evaluation,
   asynchronous embedding/analysis with queues, ANN indexing, metrics/tracing and
   cost controls, and image scanning with a maintained policy.
