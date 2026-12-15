# Interview and FDE Technical Walkthrough

This walkthrough explains SkillBridge AI as implemented in this repository and
as it would be explained to an interviewer, a forward deployed engineer (FDE)
peer, or a customer's technical stakeholder. Every statement is grounded in the
source tree or in validation runs recorded on 2026-12-15. Historical live
Bedrock runs from 2026-12-10 and 2026-12-14 are labelled as historical evidence
and were not re-run for this cleanup.

---

## 1. Product explanation

### 60-second explanation

SkillBridge AI compares one resume against a selected job description and
returns an evidence-backed gap analysis: which requirements the resume
supports, which are only partially supported, which have no supporting evidence,
a transparent alignment score, and follow-up answers grounded only in those two
documents. It is not a hiring or rejection tool; the score is a descriptive
resume-to-job match percentage that always needs human review.

The important engineering point is how the boundaries are drawn. The model
proposes structured findings; Python validates the schema, resolves every quote
and offset against the uploaded resume chunks, computes the numeric score, and
checks every chat citation against retrieved evidence. If evidence is missing or
irrelevant, the app abstains instead of inventing an answer. A deterministic
mock mode is included for local demos and is explicitly labelled as a
non-AI preview with no score.

### 3-minute explanation

**Problem.** Job seekers and coaches want a fast, inspectable answer to three
questions: which job requirements does this resume actually show evidence for,
where are the gaps, and what is worth improving? A general chat model can answer
confidently without showing which part of the resume supports a claim, and a
single prompt that returns both prose and a score is hard to audit or reproduce.

**Product flow.** A user signs in, uploads one resume and one or more job
descriptions (PDF, DOCX, or strict UTF-8 TXT), selects a resume/job pair, and
runs analysis. The backend extracts text, chunks it with page/section/source
provenance, asks the configured provider for a strict JSON assessment of each
job requirement, validates and resolves evidence quotes against the resume
chunks, then computes the alignment score in Python using explicit weights.
The UI groups requirements into fully demonstrated, partially demonstrated, and
no supporting evidence. The user can then ask grounded questions about that
pair; the server binds the question to the stored analysis and current document
versions, retrieves evidence from only those two documents, and validates every
citation before returning an answer.

**AI and RAG pipeline.** Two provider modes exist behind small interfaces. The
default `mock` provider is a deterministic literal text comparison preview, not
AI. The optional Bedrock provider calls Amazon Nova Lite
(`amazon.nova-lite-v1:0`) through the Converse API with one SDK attempt, bounded
timeout/output tokens, strict response validation, and sanitized errors. Chat
retrieval defaults to BM25 over owner-scoped chunks and can optionally use
hybrid retrieval: BM25 plus pgvector cosine search over Amazon Titan Text
Embeddings V2 (`amazon.titan-embed-text-v2:0`, 1024 dimensions), fused with
Reciprocal Rank Fusion and a calibrated vector-only distance ceiling of 0.75.
Hybrid mode never silently falls back to lexical-only if query embedding fails.

**Grounding and safety.** Model output is untrusted. Analysis output must match
strict Pydantic schemas (`extra="forbid"`); evidence references must resolve
verbatim against selected resume chunks; unsupported requirements or malformed
output are rejected with a sanitized error, never a mock fallback. Chat claims
must cite retrieved chunk IDs in the correct document scope and include an
anchor present in the cited quote. Absence claims require deterministic
full-document search of the selected job. If evidence is empty or relevance is
uncertain, the API abstains without calling the generation model. One bounded
repair attempt may re-ask the model for repairable schema/citation failures and
is fully re-validated; no threshold or grounding rule is relaxed.

**Identity, isolation, and persistence.** Outside development/test, every API
route requires a verified OIDC/JWT bearer token; the owner comes from the
verified `sub` claim. Every catalog and SQL query filters by owner, active
status, and current document version, and retrieval re-checks scope in Python.
Cross-owner, unknown, and wrong-type IDs return the same non-enumerating 404.
Development identity is loopback-only, disabled in production, and is not
authentication. The default store is process-local in-memory; PostgreSQL with
pgvector persists documents, versions, chunks, embeddings, analyses, and
revisions through two Alembic migrations. Redis provides distributed atomic rate
limiting and fails closed (`503`) in production.

**Delivery.** The repo includes a React/Vite frontend, Docker Compose local and
production-like stacks, Caddy TLS edge, CI with five jobs (offline checks,
PostgreSQL/Redis integration with zero-skip guard, frontend, Docker build/smoke,
dependency/secret scans), and AWS deployment assets documented as unverified
preparation. No AWS provisioning, deployment, hosted OIDC login, load test, or
production claim is made.

### Customer use case

**Primary user:** a job seeker working through one resume tailored to several
roles, or a career coach running a structured review session with a candidate.

**Scenario:** a candidate has one resume and three target job descriptions. They
upload the resume and each job once; all jobs are retained and selectable. For
each selected job they get a consistent view of demonstrated skills, partial
evidence (for example skills-list or personal-project evidence rather than
professional experience), and missing evidence. They can ask targeted questions
such as "Which required skills have no supporting evidence?" or "Compare my
FastAPI experience with this job's backend requirements." The output is a
conversation aid for a human advisor, not an automated hiring decision.

**Deployment context for an FDE:** the customer would run the container stack in
their own AWS account with their own OIDC identity provider, PostgreSQL/pgvector,
Redis, and Bedrock model access. The current repository is a controlled pilot:
security boundaries, failure behavior, tests, and deployment assets exist, while
hosted auth verification, deployment rehearsal, backups, observability, load
testing, and human quality review remain open.

---

## 2. System overview

```mermaid
flowchart LR
    U["Browser: React + Vite"] -->|"JSON over /api"| A["FastAPI routes"]
    A --> AUTH["OIDC/JWT identity"]
    A --> RATE["Redis rate limiter"]
    A --> ING["Ingestion and chunking"]
    A --> ANA["Analysis orchestration"]
    A --> CHAT["Grounded chat"]
    A --> CAT["Document catalog"]
    CAT --> MEM["In-memory store"]
    CAT --> PG[("PostgreSQL + pgvector")]
    ANA --> VAL["Schema + evidence validation"]
    VAL --> SCORE["Python scoring"]
    CHAT --> RET["BM25 or hybrid retriever"]
    RET --> CAT
    RET --> EMB["Titan embeddings"]
    EMB --> PG
    ANA --> LLM["Provider boundary"]
    CHAT --> LLM
    LLM --> MOCK["Mock provider"]
    LLM --> BR["Amazon Bedrock: Nova Lite"]
    A --> STATE["Analysis state repository"]
    STATE --> PG
    A --> OIDC["OIDC issuer JWKS"]
```

**Chosen design:**

- **Layered FastAPI backend:** routes in `backend/app/main.py`; settings in
  `config.py`; ingestion in `ingestion.py`; analysis in `analysis.py`; scoring
  in `scoring.py`; retrieval in `retrieval.py`; chat in `chat.py`; provider
  boundary in `providers.py` and `embeddings.py`; persistence in `catalog.py`,
  `persistence.py`, and `analysis_state.py`; security in `auth.py`, `identity.py`,
  `security.py`, and `ratelimit.py`.
- **Small protocol boundaries:** `DocumentCatalog`, `Retriever`, `LLMProvider`,
  and `EmbeddingProvider` allow deterministic fakes in tests without mocking the
  whole application.
- **Deterministic orchestration, not an autonomous agent:** the application calls
  the model for structured extraction/classification and grounded text, but
  scoring, validation, citation checks, and abstention are Python logic.

**Alternatives considered:**

| Alternative | Why not chosen |
| --- | --- |
| LangChain/LangGraph agent framework | The workflow is a bounded request/response pipeline, not open-ended planning. Direct code is easier to test, audit, and explain. |
| Single mega-prompt returning score and answer | The score would not be auditable or reproducible; citations could not be validated against stored chunks. |
| Frontend-only validation | Model output and authorization are untrusted; all critical checks run server-side. |

---

## 3. Request lifecycle

Example: `POST /api/analysis/{job_id}?resume_id={resume_id}`.

1. CORS and request-size middleware run. `harden_responses` rejects invalid or
   oversized `Content-Length` and adds security headers.
2. Rate-limit dependency identifies the caller (verified subject or client IP)
   and runs an atomic store check. It returns `429` with `Retry-After` or `503`
   when the store fails closed.
3. Identity dependency resolves the owner. A supplied bearer token is always
   verified; otherwise development identity is allowed only in development/test
   from direct loopback with no forwarding headers.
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

Upload (`POST /api/documents/resume` or `/api/documents/jobs`) validates
extension, byte size, request size, PDF pages, DOCX archive limits, extracted
characters, and strict UTF-8 text before extraction and chunking. The document
is written only after extraction/chunking succeeds. In hybrid mode, upload then
runs synchronous embedding orchestration and returns an `indexing` status; an
embedding failure does not discard the uploaded document and can be retried via
`POST /api/documents/{id}/indexing/retry`.

Chat (`POST /api/chat`) checks that the submitted analysis matches the stored
analysis and current document versions (`409` otherwise), retrieves evidence
from only the selected resume and job, validates claims/citations/absence
wording, optionally performs one bounded repair, and otherwise returns an
abstention or sanitized error.

---

## 4. Authentication and owner isolation

- **Identity source:** `app/identity.py`. `Authorization: Bearer <token>` is
  verified by `OIDCVerifier` in `app/auth.py`; the owner is the verified `sub`
  claim. The `X-Development-User` seam is accepted only when `ENVIRONMENT` is
  `development` or `test`, `DEVELOPMENT_IDENTITY_ENABLED=true`, the peer is
  loopback, and no forwarding headers are present.
- **Token validation:** algorithm allowlist (RS256/ES256 by default), asymmetric
  key types only, JWKS fetch over HTTPS with TTL cache and throttled key-rotation
  refresh, signature verification, issuer, expiry/not-before/issued-at with
  leeway, and required claims. Generic OIDC checks `aud`; Cognito mode checks
  `client_id` and requires `token_use=access` so ID tokens cannot be used as API
  access tokens. `none` and `HS*` algorithms are rejected in verification and
  production settings.
- **Production fail-closed:** `validate_production_settings` rejects startup in
  production without a live provider, PostgreSQL, Redis, positive rate limits,
  disabled development identity, HTTPS OIDC issuer/JWKS, and an explicit HTTPS
  CORS allowlist.
- **Owner isolation:** every document, indexing, analysis, chat, and delete
  route derives `owner_id` from `get_current_owner_id`. Memory catalog access
  compares `owner_id`; PostgreSQL queries filter by `d.owner_id = :owner_id`
  plus active status and current document version. Cross-owner, unknown, and
  wrong-type IDs return the same non-enumerating `404`. Retrieval re-checks
  chunk owner/document/type in Python after the catalog query
  (`_chunk_is_in_scope`).
- **Chat binding:** the server compares the submitted analysis with the stored
  analysis and current document versions. Mismatches return `409`.
- **Frontend auth:** Authorization Code + PKCE (S256) with random `state`,
  verifier, and nonce when OIDC is configured; tokens live in `sessionStorage`
  and are cleared on sign-out or `401`; no client secret is stored. This path is
  unit-tested, not verified against a hosted identity provider.

**Why this design:** standards-based OIDC removes password storage and custom
login code. Owner filtering in SQL plus a defense-in-depth Python check prevents
cross-tenant leakage even if a catalog query is wrong. The development seam
keeps local demos credential-free without creating a production backdoor.

**Trade-offs and scale:** JWKS verification is fast after cache warm-up; JWKS
caches are per process. A real organization/tenant model would add an
organization scope alongside the user owner. Hosted OIDC, token rotation, and a
real-user browser flow have not been exercised.

---

## 5. Document ingestion and provider integration

### Ingestion

- **Upload limits:** extension allowlist (`.pdf`, `.docx`, `.txt`), per-file
  byte limit, request-size middleware limit, PDF page limit, DOCX archive entry,
  per-entry, and expanded-size limits, extracted-character limit, strict UTF-8
  decoding, and non-empty check.
- **Filename safety:** backslashes are normalized and only `Path(...).name` is
  stored, so path traversal components are discarded. Files are processed from
  memory; no user-controlled filesystem path is written.
- **Extraction and chunking:** PDFs are read with PyMuPDF in reading order; DOCX
  paragraphs and tables are traversed in order; TXT headings are detected. Text
  is normalized and split by the structure-aware recursive chunker
  (`chunker_version=structure-recursive-v1`) with page, section, block type,
  table metadata, sequence, and source offsets.
- **Consistency:** the document is validated and chunked before any catalog
  write. If extraction fails, no document record exists. In PostgreSQL mode,
  document/version/chunk writes are transactional. Replacing a document
  invalidates dependent analyses.

### Provider integration

- **Mock provider:** deterministic literal text comparison preview; returns
  `mode="mock"`, `alignment_score=null`; mock chat is explicitly illustrative
  with no citations. It is not AI and has no fallback role when live providers
  fail.
- **Bedrock provider:** `BedrockProvider` calls Bedrock Runtime `converse` with
  one SDK attempt, bounded timeout and output tokens, temperature default 0, and
  sanitized error mapping. It returns text, model ID, token usage, stop reason,
  latency, HTTP status, and request ID where available. Empty/unknown/incomplete
  responses are rejected. Documented model ID is `amazon.nova-lite-v1:0` in
  `ap-southeast-2`. Missing or invalid credentials fail with a sanitized `502`
  and no mock fallback.
- **Titan embeddings:** `TitanTextEmbeddingsV2Provider` calls Bedrock Runtime
  `invoke_model` with `amazon.titan-embed-text-v2:0`, 1024 dimensions,
  `normalize=true`, one attempt, strict response validation, and sanitized error
  mapping. Live embedding execution is disabled by default and enabled
  explicitly by configuration or a bounded pilot script.
- **Analysis validation and scoring:** model JSON must match strict schemas
  (`extra="forbid"`). Missing assessments cannot carry evidence; non-missing
  assessments require evidence. Quotes and offsets must resolve verbatim against
  canonical resume chunks. Python computes
  `100 * sum(weight * match_value) / sum(weight)` with required weight 2,
  preferred 1, full 1, partial 0.5, missing 0. The model never supplies the
  numeric score.

**Trade-offs and scale:** synchronous one-request-per-chunk embedding is simple
with clear failure semantics but slow for large corpora and holds the upload
request. At scale: a queue, batched embedding, idempotent backfill, and
re-embedding job for model-version changes. Provider calls are one attempt per
call; transport retries/backoff/circuit breakers are not implemented.

---

## 6. Retrieval, RAG, grounding, and abstention

- **Default lexical mode:** BM25 over chunks scoped to the selected documents and
  owner. Deterministic and requires no network or embedding service.
- **Hybrid mode:** requires `DOCUMENT_STORE=postgres`,
  `EMBEDDING_LIVE_EXECUTION_ENABLED=true`, and `RETRIEVAL_MODE=hybrid`; settings
  validation rejects incomplete combinations.
- **Per-document candidate pools:** up to 10 lexical candidates and 10 vector
  candidates per selected document, with at most 3 eligible chunks per document
  passed to chat generation.
- **Vector gate:** lexical candidates are always eligible. A vector-only
  candidate is admitted only when cosine distance is finite and below `0.75`, a
  value calibrated on historical live Titan distances
  (`VECTOR_ONLY_DISTANCE_CEILING`).
- **RRF:** each list contributes `1 / (60 + rank)` to its chunk; duplicate chunks
  are merged and sorted by fused score, with exact ties preferring lexical chunks
  then document sequence/ID (`reciprocal_rank_fusion`). RRF avoids calibrating
  BM25 scores against cosine distances.
- **Focus filtering:** `completeness.py` classifies the question and may add
  deterministic full-document matches for job, candidate, or comparison
  questions. Candidate questions return resume chunks only; job questions return
  job chunks only; comparison questions search each side for terms attributed to
  it. The selected job and owner bound every path.
- **Degradation visibility:** the response includes a retrieval summary with
  lexical/vector candidate counts, unembedded chunks, degraded flag, and
  relevance status. Final metadata is recomputed after focus filtering and
  augmentation; empty final evidence never keeps a stale `relevant` status.
- **No silent fallback:** query-embedding failure raises
  `RetrievalUnavailableError`, mapped to a sanitized `503`.

### Grounding, citations, and abstention

- Uploaded documents and excerpts are labelled as untrusted data; prompt
  injection is treated as an input risk and is not eliminated.
- Every AI requirement must match a strict schema; invalid chunks, offsets,
  document IDs, or unsupported requirements reject the whole analysis.
- Chat claims must cite chunk IDs present in the retrieved evidence for the
  claim's document scope (`resume` or `job`), and a quoted anchor must appear in
  the cited chunk.
- Absence claims ("not explicitly listed") are accepted only when deterministic
  search of the complete selected job document confirms the term is absent, the
  term is in the server-computed absence scope, and wording avoids definitive
  absence claims such as "not required".
- If final evidence is empty or relevance is uncertain, or the model reports
  insufficient evidence, the API returns an explicit abstention answer with no
  citations and does not generate an unsupported answer.
- Citation validation proves membership and anchor presence, **not semantic
  entailment**. Contradictory evidence handling remains a known limitation
  requiring human review; retrieval can miss a contradictory passage.

**Trade-offs and scale:** vector-only retrieval adds synonym recall but has a
threshold problem and can return topically similar non-supporting passages. Exact
pgvector search is used instead of an ANN index because filtered scans are small
at this scale; an ANN index can return fewer than `top_k` under selective
owner/document filters and would need calibration before adoption. An unmeasured
human-labelled quality set is a documented gap.

---

## 7. Persistence and data design

- **Memory mode (default):** process-local documents, analyses, and state; lost
  on backend restart. Suitable for local demo and tests.
- **PostgreSQL with pgvector:** tables cover documents, document versions,
  document chunks, embeddings, embedding operations, analyses/revisions, and
  Alembic version tracking. Owner, status, version, and unique constraints keep
  current-version reads deterministic and prevent duplicate chunk/version rows.
- **Catalog behavior:** only the active current version is readable. Deleting a
  document cascades related rows in PostgreSQL and invalidates analyses.
- **Embeddings:** rows store model ID, dimensions, preprocessing version,
  chunk/version foreign keys, and a pgvector vector column. Search only considers
  rows matching active model, preprocessing version, query dimension, and
  non-zero norm. Compatible embeddings are reused on retry; changing model
  requires re-embedding, and unembedded chunks are counted as
  `unembedded_chunks`.
- **Migrations:** two Alembic revisions:
  `001_stage3a_persistence.py` (documents, versions, chunks, embeddings,
  embedding operations) and `002_analysis_state.py` (durable analyses and
  document-revision counters). `migrations/env.py` selects the application
  `DATABASE_URL` in normal runs and a dedicated integration URL only when
  integration opt-ins are explicitly enabled.
- **Execution model:** migrations run in a one-shot `migrate` Compose service
  before backend starts; API replicas never migrate on startup. Compose
  `depends_on` uses `service_completed_successfully`.
- **Connection handling:** SQLAlchemy engine uses `pool_pre_ping`, bounded pool
  size/overflow/timeout and recycle. Cleanup disposes the engine on shutdown.
- **Indexing locks:** a PostgreSQL session-level advisory lock on a dedicated
  connection prevents concurrent indexing of the same owner/document
  version/model/preprocessing scope; the retry endpoint returns `409` on
  conflict. Stale `running` operation rows are marked failed by the next
  successful operation. There is no background reaper.

**Trade-offs and scale:** migrations are forward-only; there is no automated
backup/restore procedure, drill, or RPO/RTO definition. At larger scale,
migration runners must be coordinated per release and backups/restore drills
must exist.

---

## 8. Failure handling and retry behavior

- **Sanitized error mapping:** `401/403` authentication, `404` non-enumerating
  missing/wrong-owner/wrong-type, `409` stale analysis/mismatched versions or
  indexing conflict, `413/415/422` upload/validation, `429` rate limit, `502`
  provider or invalid model output, `503` storage/retrieval/Redis
  unavailability, generic `500` otherwise. Validation errors do not echo request
  values.
- **No fake success:** provider failures and invalid output never fall back to
  mock. Hybrid query-embedding failure returns `503`. Redis rate-limit outage
  fails closed in production and returns `503` with `Retry-After`.
- **Bounded repair:** at most one repair call is made for repairable schema,
  citation, grounding, or analysis JSON-syntax rejections. The repair uses the
  same evidence and re-validates fully. Repair is disabled for incomplete or
  unsupported-content outputs. Original and repair failures are logged with
  request IDs, token counts, and latency; repair never bypasses schema or
  grounding checks. Transport/provider errors still have no retry, backoff,
  circuit breaker, or dead-letter path.
- **Indexing retry:** upload persists the document first, then embeds chunks. A
  failure marks indexing partial/failed with a `retryable` flag; the frontend
  shows a Retry indexing action calling the owner-scoped retry endpoint, and
  compatible vectors are reused. Provider and persistence failures are
  retryable; rejected input is not. Finalization errors are logged without
  replacing the original exception.
- **Stale state:** analysis and chat re-check document versions and stored
  analysis binding under the state lock; mismatches return `409` instead of
  serving stale results.
- **Logging:** a sensitive-data filter redacts bearer tokens, JWTs, and secret
  query parameters. Provider logs include request ID, model ID, latency, token
  counts, and outcome without prompt/document text.
- **Frontend:** API responses are validated at the client boundary; network,
  auth, conflict, validation, provider, and availability errors map to
  actionable messages. Loading, empty, and error states exist. The UI's header
  notice and empty state are mode/storage-neutral rather than hard-coding mock
  or memory-only behavior.

---

## 9. Deployment architecture

### Local and production-like Compose

```text
Browser
  │  http://localhost:8080 (local) or HTTPS (Caddy / CloudFront)
  ▼
Caddy edge (proxy)
  ├── /api/* ──► backend:8000 (FastAPI, Uvicorn, UID 10001)
  └── /*     ──► frontend:8080 (nginx-unprivileged, UID 101)

backend ──► db:5432    (pgvector/pgvector:pg17)
backend ──► redis:6379 (redis:7-alpine, password + AOF)
migrate ──► db         (one-shot alembic upgrade head, exit 0)
```

- **Backend image:** two-stage build; runtime copies only pinned runtime
  requirements in `/opt/venv`, app, migrations, scripts, and Alembic config. Runs
  as UID/GID `10001`, `STOPSIGNAL SIGTERM`, exec-form uvicorn, read-only root
  filesystem in Compose, tmpfs `/tmp`, `no-new-privileges`, and health check
  `/api/ready`. Uvicorn `--no-proxy-headers` trusts only `TRUSTED_PROXY_IPS`,
  preventing spoofed `X-Forwarded-For` from bypassing IP rate limits.
- **Frontend image:** Node build stage runs `npm ci` and Vite build; runtime uses
  `nginx-unprivileged` on port 8080 as UID 101, with a CSP whose API/OIDC origins
  are injected at build time from public build args (no secrets). SPA fallback
  and cache headers are configured.
- **Compose topology:** production-like `docker-compose.yml` runs PostgreSQL 17
  with pgvector, Redis 7, one-shot migrate, backend, frontend, and Caddy edge.
  PostgreSQL and Redis are on an internal network with no published host ports;
  only the proxy exposes 80/443. `docker-compose.local.yml` is a loopback-only
  overlay binding backend to `127.0.0.1:8000` and Caddy to `127.0.0.1:8080` with
  mock provider and development identity.
- **Bedrock overlay:** `docker-compose.bedrock.yml` is opt-in, sets
  `LLM_PROVIDER=bedrock`, and mounts a host `.aws` directory read-only. No
  credentials are baked into images or build contexts; `.dockerignore` excludes
  env files, keys, credentials, tests, caches, and Git data.
- **Development-identity caveat:** because `X-Development-User` is accepted only
  from a direct loopback peer, browser upload/analysis/chat through Caddy or a
  published port returns `403` until a real OIDC provider is configured. This
  security behavior is intentional and was not weakened for Docker.

### AWS deployment preparation (unverified)

- `deploy/aws/` contains an EC2/CloudFormation/CloudFront demo procedure and
  scripts (preflight, provision, deploy, rollback, cleanup, status). These are
  assets and procedures, not evidence of a current deployment; no provisioning
  or deployment was performed.
- `docs/DOCKER_DEPLOYMENT.md` additionally documents a future ECS
  Fargate/ECR/RDS/ElastiCache/S3/CloudFront design as a preparation guide only.
  Nothing in that design was provisioned or tested.
- Release considerations documented there: immutable image tags, one-off
  migration task before rollout, `/api/ready` health checks through the public
  edge, secrets injection via SSM/Secrets Manager, TLS/HSTS, log aggregation,
  and rollback to a previous immutable image/revision. None is verified live.

### CI/CD

One workflow, `.github/workflows/ci.yml`, on pull requests and pushes to `main`,
with `contents: read`, no `pull_request_target`, no secrets referenced, and no
AWS/Bedrock calls:

- **backend:** Ruff, mypy, offline pytest, deterministic evaluation scripts.
- **backend-integration:** PostgreSQL 17/pgvector and Redis service containers,
  Alembic upgrade, full pytest with integration required, zero-skip guard.
- **frontend:** `npm ci`, ESLint, TypeScript type check, node tests, production
  build.
- **docker:** validates production-like/local/Bedrock Compose configs, builds
  both images, asserts non-root UIDs, smoke tests backend health/readiness and
  frontend SPA deep links.
- **security:** `pip-audit`, `npm audit --audit-level=high`, gitleaks working-tree
  secret scan.

---

## 10. Engineering decisions and trade-offs

| Decision | Benefit | Cost / limitation |
| --- | --- | --- |
| Direct orchestration instead of an agent framework | Bounded, testable, auditable flow; no hidden tool loops | Synchronous request latency; no planner/async workers |
| Model proposes, Python validates and scores | Reproducible score, enforceable evidence/citation rules | Extra schema/offset complexity; cannot fix semantic entailment |
| Strict schemas with `extra="forbid"` | Rejects unexpected or malformed output early | Provider naming/phrasing differences cause 502 and require one bounded repair |
| Mock mode is explicit and not AI | Local demo works without AWS; no fake AI claims | Mock output cannot demonstrate real analysis quality |
| BM25 default + hybrid opt-in | Zero external AI dependency for basic use; semantic recall when configured | Hybrid needs PostgreSQL, pgvector, and live embedding permissions |
| RRF + calibrated vector-only ceiling | Avoids score calibration; preserves lexical recall; bounded semantic risk | Ceiling tuned on small synthetic set; can admit/deny borderline passages |
| Exact pgvector scan | Accurate under selective owner/document filters | Scales with chunk count; ANN needs filter-aware calibration |
| OIDC owner isolation + loopback dev seam | No custom password store; safe local demo | Hosted IdP flow unverified; Docker browser flow needs OIDC |
| Postgres for documents, chunks, embeddings, analyses | Transactional persistence and owner filtering in one store | Forward-only migrations; no backup/restore automation |
| One repair attempt, one SDK attempt | Bounded cost and deterministic failure semantics | Transport failures are not retried; availability depends on provider |
| Redis atomic Lua limiter | Shared windows across instances; fail closed | Single Redis instance not HA; rate-limit abuse untested under load |
| Non-root containers, read-only root | Smaller attack surface; clear container hygiene | No image CVE scanner/SBOM/digest pinning yet |

---

## 11. Testing, validation, and evidence

| Layer | What it proves | What it does not prove |
| --- | --- | --- |
| Offline backend tests (`742 passed, 66 skipped` on 2026-12-15) | Deterministic logic: ingestion, chunking, analysis validation, scoring arithmetic, retrieval, RRF, chat citation/grounding rules, abstention, auth/JWT with mock JWKS, owner isolation, upload validation, rate limiting with fakes, provider error mapping | Live model accuracy; real service integration in the offline subset |
| Integration tests (`808 passed, 0 skipped` recorded 2026-12-15 with real PostgreSQL 17/pgvector and Redis; not re-run in final cleanup) | Real persistence, migrations up/down/idempotency, owner-filtered SQL and vector search, concurrent indexing locks, real Redis atomic windows and failure behavior | Hosted OIDC, AWS deployment, load/soak behavior |
| Frontend tests (`39 passed` on 2026-12-15) | Auth PKCE/token validation logic, Vite loopback binding, API error mapping and response validation, indexing retry action/response/conflict handling | Full browser UI interactions in CI (historical browser evidence exists separately) |
| Deterministic evaluations | Score arithmetic (18 cases), fake golden benchmark (10/10), retrieval fixture metrics on hand-assigned vectors (12 cases, 7 scored), 5 structured chat contract cases | General classification accuracy, semantic entailment, human relevance judgement |
| Historical live evidence (2026-12-10 and 2026-12-14, synthetic data) | Bounded Nova Lite/Titan runs verified integration, hybrid retrieval, citations, abstention, failure paths, and a documented reliability remediation | Not re-run in this cleanup; not a reproducible offline check; not an accuracy benchmark |
| Docker/Compose | Image builds, non-root UIDs, health/readiness, SPA deep link, migrations, persistence, graceful shutdown recorded 2026-12-15; Compose config re-validated in cleanup | AWS deployment, load, backup/restore, hosted OIDC browser E2E |

The tests use mocks only at external boundaries (provider, JWKS, Redis/Lua
behavior in unit tests). Integration tests use real database and Redis services
with deterministic fixtures. No existing fixture, threshold, or assertion was
removed to obtain a green run. The local Node version here was v22.12.0 (below
`frontend/package.json` engine `>=22.13.0 <23`); all frontend checks passed, and
CI uses Node 22.13+.

Historical live evidence is documented in
[`docs/evaluation.md`](evaluation.md),
[`docs/LIVE_RELIABILITY_REMEDIATION.md`](LIVE_RELIABILITY_REMEDIATION.md),
[`docs/evidence/live-demo/README.md`](evidence/live-demo/README.md), and
[`docs/evidence/rag-pilot-ledger.json`](evidence/rag-pilot-ledger.json).
Committed screenshots exist for both the mock-mode journey
(`docs/evidence/m4a4/screenshots/`, 21 images) and the genuine 2026-12-14 live
browser capture (`docs/evidence/live-demo/screenshots/`, 6 images).

---

## 12. Limitations and future improvements

- Mock mode is deterministic and explicitly not AI; it shows no numeric score.
- Live model quality, prompt-injection resistance, and semantic entailment are
  not measured. Citation checks prove membership and anchor presence, not truth.
- No hosted OIDC login, AWS deployment, TLS verification through a public edge,
  load test, backup/restore drill, metrics/tracing, alerting, or cost
  attribution was exercised.
- Synchronous upload/analysis; one embedding request per chunk; exact vector
  scan; forward-only migrations; no image CVE scanner, SBOM, digest pinning, or
  coverage gate.
- Extraction is best-effort; no OCR or malware scan.
- Conflicting evidence can still be answered one-sidedly by the model; human
  review is required.
- Next steps: human-labelled evaluation set with thresholds, asynchronous
  embedding/backfill and analysis workers, ANN indexing once scans grow, shared
  observability, hosted OIDC and deployment verification, backup/restore and
  load-test evidence.

---

## 13. FDE Q&A and likely panel questions

**Q: Explain the product to a non-technical customer in one minute.**
It is a resume-to-job gap review assistant. Upload a resume and a job
description, and it shows which requirements the resume demonstrates, which are
partially supported, and which have no evidence, with a transparent score and
plain-language explanations. The score is a conversation aid, not a hiring
decision, and every claim should be checked by a human. It can also answer
follow-up questions using only those two documents.

**Q: What is the customer problem and why not just use a chat model?**
A chat model can write a convincing comparison without showing provenance and can
invent a score. Here the model's output is constrained to a schema, quotes are
resolved against the resume chunks, the score is computed in Python, and chat
answers must cite retrieved evidence or abstain. The trade-off is stricter
failure behavior (sanitized errors) and less free-form flexibility.

**Q: Is this really RAG, or just an LLM call?**
Both analysis and chat use the provider boundary, and chat uses scoped retrieval
over the selected documents. The default is BM25 lexical retrieval; optional
hybrid retrieval fuses BM25 candidates with pgvector cosine search using RRF,
then passes at most three excerpts per document to the generation model. Chat
claim citations are validated against the retrieved chunk IDs, and insufficient
or uncertain evidence leads to deterministic abstention. No semantic-entailment
claim is made.

**Q: How do you prevent hallucinated citations?**
Only chunk IDs retrieved for the selected documents are accepted. Claims must
cite evidence in their document scope (`resume` or `job`) with an anchor present
in the cited quote. Absence claims require deterministic full-document search of
the job and reject definitive wording such as "not required". Analysis evidence
must resolve verbatim by chunk ID and offsets. Schema/citation/grounding failures
return sanitized errors and never fall back to mock. One bounded repair attempt
re-validates everything. This prevents invented citations, but it is not proof of
semantic entailment.

**Q: How is multi-user tenant isolation enforced?**
The owner comes from the verified OIDC `sub` (or the loopback-only development
identity in development/test). Every query filters by owner, active status, and
current document version in SQL or memory; retrieval re-checks chunk scope in
Python; cross-owner, unknown, and wrong-type IDs return the same 404. Chat is
bound to the stored analysis and current document versions and returns 409 when
stale. Production startup refuses to start with development identity enabled or
without HTTPS OIDC configuration.

**Q: What happens when the AI provider fails or returns bad output?**
The Bedrock provider makes one SDK attempt with bounded timeouts and token caps,
validates the response shape, and maps failures to sanitized errors. Invalid
JSON, missing/extra fields, unverifiable evidence, invalid citations, or
ungrounded claims produce a sanitized 502 rather than a partial or mock result. A
single bounded repair call may be attempted for repairable structured-output
failures, using the same evidence and full re-validation. Provider transport
errors are not retried in a loop; a production deployment would need an explicit
retry/backoff and observability policy around those failures.

**Q: How do uploads stay safe?**
Upload validation checks extension allowlist, byte size, request size, PDF page
limit, DOCX archive entry/size/expanded-size limits, extracted-character limit,
strict UTF-8 decoding, and filename basename normalization. Files are processed
in memory; extraction/chunking must succeed before a document record is written.
No OCR or malware scanning is implemented, so a deployment should add an AV/CDR
step and content-type verification if that becomes a requirement.

**Q: How does data persist and what happens on restart?**
Default memory mode is process-local: documents, analyses, and chat state are
lost when the backend restarts. PostgreSQL with pgvector persists documents,
versions, chunks, embeddings, analyses, and revisions through Alembic migrations
(`001_stage3a_persistence` and `002_analysis_state`). Hybrid upload saves the
document before synchronous embedding; partial failures preserve the document
and expose retryable indexing status, and the UI can call the owner-scoped retry
endpoint. There is no batch backfill or background reaper.

**Q: Would you deploy this to a customer's AWS account today?**
Not as a production-ready system. The repository has Docker images, Compose
stacks, CI, security controls, and AWS preparation assets, but no AWS resource
was provisioned, hosted OIDC sign-in was never exercised, and there is no
load/soak evidence, backup/restore drill, metrics/tracing/alerting, or human
quality evaluation. A sensible next step is a controlled pilot in the
customer's account: configure hosted OIDC/Cognito, deploy the composed stack
with managed PostgreSQL/Redis, verify `/api/health` and `/api/ready` behind TLS,
run a load and failure-injection exercise, add backup/restore and observability,
and evaluate a human-labelled sample before any wider rollout.

**Q: What did you actually test, and what are you not claiming?**
On 2026-12-15 the offline backend suite passed 742 tests with 66 opt-in
integration tests skipped; the earlier quality pass recorded 808 passed and 0
skipped with real PostgreSQL 17/pgvector and Redis; frontend tests passed 39;
Ruff, mypy, ESLint, TypeScript, production build, and Compose config validation
passed; deterministic evaluation scripts ran as documented. Historical bounded
live Nova Lite/Titan runs in `ap-southeast-2` on synthetic text are recorded for
2026-12-10 and 2026-12-14, not re-run here. I do not claim general model
accuracy, semantic entailment, hosted OIDC verification, an AWS deployment, or
production readiness.

**Q: Why build custom retrieval/validation instead of using a framework?**
The workflow is a bounded pipeline: ingest, retrieve, generate structured
output, validate, score, cite, abstain. A framework would add hidden control
flow and dependencies without solving the actual requirements. Small protocol
boundaries keep the provider and storage replaceable and let tests exercise
deterministic fakes. The cost is that async orchestration, retries, and
observability must be added deliberately rather than inherited from a framework.

**Q: How would you scale this for a customer with many concurrent users?**
Move upload-time embedding and analysis onto a queue with workers, batch
embedding requests, add idempotent backfill/re-embedding jobs, add an ANN index
only after calibrating owner/document-filtered queries, run multiple API
instances behind the existing Redis atomic rate limiter, and add metrics,
tracing, and cost attribution per tenant. The current synchronous design keeps
behavior easy to reason about and is suitable for a controlled pilot, but
request latency and provider quota behavior at scale are unmeasured.

**Q: What is the biggest technical risk you would flag to a customer?**
The biggest risks are unverified hosted authentication and deployment, and the
residual reliability of live model structured output. The 2026-12-14 reliability
pass fixed concrete citation/grounding failures and recorded 4/4 first-try
verifier successes after fixes, but provider output is non-deterministic and
conflicting evidence is still handled weakly. I would pair a pilot with a
human-reviewed evaluation sample, bounded provider failure metrics, and a clear
operator runbook before expanding usage.

**Q: Mock mode vs live mode — what should a demo show?**
Mock mode is a deterministic literal comparison preview for local workflow
demonstration; it is labelled LOCAL MOCK PREVIEW, shows no numeric score, and its
chat is illustrative with no citations. It must not be presented as AI quality.
Live mode uses Bedrock Nova Lite and optionally Titan embeddings with hybrid
retrieval and shows the real analysis, citations, retrieval metadata, or
sanitized provider errors. Committed mock screenshots and the 2026-12-14 live
browser capture are kept separate and labelled by date and mode.
