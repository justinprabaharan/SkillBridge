# SkillBridge AI

SkillBridge AI is a candidate-facing resume-to-job analysis assistant. Upload one resume and one or more job descriptions, select a pair, and get a structured comparison: which job requirements are supported by resume evidence, which are only partially supported, which have no supporting evidence, a transparent alignment score, and follow-up answers grounded in the two selected documents.

It is deliberately **not** a hiring or rejection tool. The alignment score is a descriptive resume-to-job percentage, not a probability of being hired. All output requires human review.

## The problem

Job seekers and career coaches need a fast, inspectable answer to: *which parts of this job description does this resume actually support, which parts have no supporting evidence, and what should I improve?* Generic chat interfaces can produce confident text without showing where claims came from. SkillBridge AI constrains model output to a schema, resolves evidence against the uploaded documents, validates citations in Python, computes the score in code, and abstains when evidence is insufficient.

### Who it is for

- **Job seekers** comparing one resume against multiple roles and preparing for interviews.
- **Career coaches or advisors** running a structured, evidence-backed gap review with a candidate.
- **Engineers evaluating an applied-AI workflow** that shows ingestion, retrieval, structured generation, grounding, persistence, auth isolation, and failure handling end to end.

## Implemented capabilities

| Capability | Status / boundary |
| --- | --- |
| PDF, DOCX, and strict UTF-8 TXT upload; validation, normalization, structure-aware chunking with page/section/source provenance | Implemented and tested offline |
| One resume, multiple retained job descriptions, selection, re-analysis, and confirmed deletion | Implemented; mock-mode browser evidence committed |
| Deterministic `mock` provider: literal text comparison preview with no numeric score and explicitly labelled mock chat | Implemented; default local mode, **not AI** |
| Amazon Bedrock provider (`BedrockProvider` via Converse, documented model `amazon.nova-lite-v1:0`) for structured analysis and grounded chat | Implemented; historical synthetic live run recorded 2026-12-14, not re-run in this cleanup |
| Strict Pydantic schemas, evidence quote/offset resolution, deterministic Python scoring | Implemented and tested offline |
| BM25 lexical retrieval over the selected resume and job | Implemented and tested offline; default |
| Optional hybrid retrieval: BM25 + pgvector cosine search fused with Reciprocal Rank Fusion and a calibrated vector-only distance gate | Implemented; tested offline and with PostgreSQL/pgvector integration tests |
| Grounded chat with schema validation, citation membership checks, anchor/scope checks, absence handling, and abstention | Implemented and tested offline; bounded historical live verification on synthetic data |
| PostgreSQL/pgvector persistence for documents, chunks, embeddings, analyses, and revisions; Alembic migrations | Implemented; tested against PostgreSQL 17/pgvector |
| Redis-backed distributed rate limiting; in-process limiter for development | Implemented and tested |
| OIDC/JWT bearer verification with owner-scoped access; loopback-only development identity | Implemented and unit-tested with mock JWKS; hosted identity provider not exercised |
| Docker Compose local stack and production-like stack; AWS deployment scripts/design as assets | Local stack verified 2026-12-15; AWS deployment/provisioning not performed |
| MCP, agents, autonomous tool use, salary/market data, ANN indexing, background job queues | **Not implemented** and not claimed |

## Architecture

```mermaid
flowchart LR
    U[Browser: React + Vite] -->|JSON /api| A[FastAPI API]
    A --> AUTH[OIDC/JWT identity]
    A --> RL[Redis rate limiter]
    A --> ING[Ingestion and chunking]
    A --> ANA[Analysis orchestration]
    A --> CHAT[Grounded chat]
    A --> CAT[Document catalog]
    CAT --> MEM[In-memory store]
    CAT --> PG[(PostgreSQL + pgvector)]
    ANA --> VAL[Schema + evidence validation]
    VAL --> SCORE[Python scoring]
    CHAT --> RET[BM25 or hybrid retrieval]
    RET --> CAT
    RET --> EMB[Titan embeddings]
    EMB --> PG
    ANA --> LLM[Provider boundary]
    CHAT --> LLM
    LLM --> MOCK[Mock provider]
    LLM --> BR[Amazon Bedrock: Nova Lite]
    A --> STATE[Analysis state repository]
    STATE --> PG
```

The backend is layered as routes → services → repositories/providers. `backend/app/main.py` parses requests, calls services, and maps errors to HTTP; provider, storage, retrieval, prompt, and validation logic live in separate modules behind small protocols so tests use fakes.

### Actual stack

- **Backend:** Python 3.13, FastAPI, Pydantic v2, SQLAlchemy, Alembic, psycopg, pgvector, boto3, PyMuPDF, python-docx, Redis client.
- **Frontend:** React 19, TypeScript, Vite 6, Node 22 test runner for config/auth/API-client tests.
- **Data:** PostgreSQL 17 with pgvector, Redis 7; in-memory mode and BM25 lexical retrieval by default.
- **AI:** Amazon Nova Lite (`amazon.nova-lite-v1:0` in documented configuration) for structured generation; Amazon Titan Text Embeddings V2 (`amazon.titan-embed-text-v2:0`, 1024 dimensions) for optional hybrid retrieval. No Anthropic, OpenAI, LangChain, or agent framework is implemented.
- **Packaging:** Docker multi-stage images (backend non-root UID 10001, frontend `nginx-unprivileged` UID 101), Docker Compose, Caddy TLS edge.

## How the application works

1. **Ingestion.** Uploads are validated by extension, size, PDF page limit, DOCX archive limits, extracted-character limit, and strict UTF-8 decoding. PDFs are read with PyMuPDF; DOCX paragraphs and tables are traversed in order; TXT headings are detected. Text is split into page- and section-aware chunks with sequence, version, page, section, block/table metadata, and source offsets.
2. **Analysis.** `POST /api/analysis/{job_id}?resume_id={resume_id}` loads the owned resume/job pair. In AI mode the provider receives the resume and job text plus chunk-addressed resume metadata and returns JSON. Pydantic rejects malformed or unexpected fields; evidence quotes and offsets must resolve verbatim against the selected resume chunks; invalid or ungrounded output returns a sanitized `502` with no mock fallback. In mock mode, a deterministic literal comparison preview runs instead and returns `mode="mock"`, `alignment_score=null`.
3. **Scoring.** Python computes `100 * sum(weight * match_value) / sum(weight)` with required weight `2`, preferred `1`, full match `1`, partial `0.5`, missing `0`. The model never supplies the numeric score.
4. **Review.** The UI groups requirements into fully demonstrated, partially demonstrated, and no supporting resume evidence. Missing evidence does not prove the candidate lacks the skill; skills-list and personal-project evidence is treated as partial rather than proof of professional experience.
5. **Chat.** `POST /api/chat` accepts the selected IDs, question, and validated analysis. The server checks that the analysis matches the stored analysis and current document versions (`409` otherwise), retrieves evidence from only those two documents, augments job/candidate/comparison questions with deterministic full-document search metadata, generates a structured answer, validates citations, and abstains when evidence is insufficient.

### AI/RAG pipeline

- **Analysis prompt** (`skillbridge-analysis-v1`) sends the complete selected documents as untrusted data and requires chunk-local evidence references.
- **Chat prompt** (`skillbridge-grounding-v8`) sends the question, validated analysis metadata (without analysis-time chunk IDs), retrieved excerpts, and a server-computed source-search coverage block. The complete documents are not sent to the chat model.
- **Chat context cap:** at most three retrieved chunks per document (chunking uses a default 900-character maximum); question capped at 2,000 characters.
- **Default retrieval (lexical):** BM25 over owner-scoped chunks of the selected documents; deterministic and requires no embedding service.
- **Optional retrieval (hybrid):** per selected document, up to 10 lexical and 10 vector candidates; Reciprocal Rank Fusion (`1 / (60 + rank)`) merges rankings. Lexical candidates are always eligible; a vector-only candidate must have finite cosine distance below the calibrated `0.75` ceiling. Query embedding failure returns `503`; hybrid mode never silently falls back to lexical-only.
- **Provider boundary:** `LLMProvider`/`EmbeddingProvider` protocols isolate the SDK. Bedrock uses one SDK attempt per call with bounded timeout/output tokens and sanitized error mapping. The mock provider is a deterministic preview, not AI.

### Grounding, citations, and abstention

- Uploaded documents and excerpts are labelled as untrusted data; prompt injection is treated as an input risk and is not eliminated.
- Every AI requirement must match a strict schema; missing assessments cannot carry evidence, and non-missing assessments require evidence resolving to a selected resume chunk with a verbatim quote and valid offsets.
- Chat claims must cite chunk IDs present in the retrieved evidence for the claim's document scope (`resume` or `job`), and a quoted anchor must appear in the cited chunk.
- Absence claims ("not explicitly listed") are accepted only when deterministic search of the complete selected job document confirms the term is absent, the term is in the server-computed absence scope, and wording avoids definitive absence claims such as "not required".
- If final evidence is empty or relevance is uncertain, or the model reports insufficient evidence, the API returns an explicit abstention answer with no citations and does not generate an unsupported answer.
- Citation validation proves membership and anchor presence, **not semantic entailment**. Contradictory evidence handling remains a known limitation requiring human review.
- A bounded one-shot repair call (`LLM_REPAIR_ENABLED=true`) may retry rejected structured output with the same evidence and full re-validation; it never relaxes schema, citation, or grounding checks.

## Security and tenant isolation

- **Development identity:** `X-Development-User` is accepted only when `ENVIRONMENT` is `development` or `test`, `DEVELOPMENT_IDENTITY_ENABLED=true`, the peer is a direct loopback connection, and forwarding headers are absent. It is spoofable and is **not authentication**.
- **OIDC/JWT:** outside development/test every API route requires a verified bearer token. Verification checks asymmetric signing algorithm allowlist, JWKS signature, issuer, expiry/not-before/issued-at with leeway, and audience or Cognito `client_id` plus `token_use=access`. ID tokens are not accepted as API access tokens. Configuration fails closed; production startup rejects insecure settings.
- **Owner isolation:** every document, indexing, analysis, chat, and delete route derives the owner from the verified identity. Unknown, wrong-owner, and wrong-type document IDs return non-enumerating `404`. PostgreSQL queries filter by owner, active status, and current version; retrieval re-checks chunk scope in Python. Chat binds to the stored analysis and current document versions.
- **Upload safety:** extension allowlist, per-file and request-size limits, PDF page cap, DOCX entry/size/expanded-size caps, extracted-text cap, filename basename normalization, strict TXT decoding. No OCR or malware scanning.
- **Rate limiting:** per-user and per-IP sliding windows for upload, analysis, chat, and anonymous traffic. Redis is required in production and fails closed (`503`) on outage.
- **Production validation:** `ENVIRONMENT=production` refuses to start without a live LLM provider, PostgreSQL, Redis, HTTPS OIDC issuer/JWKS, explicit HTTPS CORS allowlist, positive rate limits, and disabled development identity.
- **Logging and headers:** sensitive-data filter redacts bearer tokens, JWTs, and secret query parameters; provider logs include request ID, model ID, latency, token counts, and outcome without prompt/document text. Nginx sets CSP, HSTS, `X-Content-Type-Options`, `Referrer-Policy`, frame protection, and `Permissions-Policy`.
- **Frontend auth:** Authorization Code + PKCE (S256) with random `state`, verifier, and nonce when OIDC is configured; tokens are stored in `sessionStorage` and cleared on sign-out or `401`; no client secret is stored.

No hosted identity provider, real-user tenant, penetration test, or compliance certification is claimed.

## Prerequisites

- Python 3.13 (verified with 3.13.3).
- Node.js 22.13+ within Node 22 (package engine constraint; local verification here used v22.12.0 / npm 10.9.0, below the engine bound) and npm 10.
- No AWS account, PostgreSQL, or Redis for the default mock/lexical/memory mode.
- Docker Desktop or Docker Engine with Compose v2.24+ for the container stack.

## Local setup

### 1. Backend (mock mode, no AWS or database required)

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
cd backend
$env:LLM_PROVIDER = "mock"
$env:ENVIRONMENT = "development"
$env:CORS_ORIGINS = "http://127.0.0.1:5173"
python -m app.dev_server --reload
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements-dev.txt
cd backend
export LLM_PROVIDER=mock ENVIRONMENT=development CORS_ORIGINS=http://127.0.0.1:5173
python -m app.dev_server --reload
```

The launcher binds `127.0.0.1:8000`, disables proxy-header processing, and serves `GET /api/health` and `GET /api/ready`. Run from `backend` so `.env` is loaded; process environment variables override the file.

### 2. Frontend

In a second terminal:

```powershell
cd frontend
npm.cmd install
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --port 5173 --strictPort
```

Open `http://127.0.0.1:5173`. Vite binds loopback and rejects unsafe host overrides. `VITE_API_BASE_URL` is embedded at build time.

### Environment configuration

| File | Purpose |
| --- | --- |
| `backend/.env.example` | Backend settings: mock default, upload/chunk limits, CORS, rate limits, optional PostgreSQL/hybrid/OIDC/Bedrock values |
| `frontend/.env.example` | Browser build config: API base URL, public OIDC/PKCE values, development identity header |
| `.env.example` | Local Docker Compose defaults; copy to root `.env` (ignored by Git) |
| `deploy/.env.example` | Production-like Compose placeholders for OIDC, CORS, passwords, Redis, Bedrock; copy to `deploy/.env` (ignored by Git) |

Never commit a filled `.env`. `backend/.env.example` keeps `LLM_PROVIDER=mock`, `DOCUMENT_STORE=memory`, `RETRIEVAL_MODE=lexical`, and `EMBEDDING_LIVE_EXECUTION_ENABLED=false` by default.

### Optional: Bedrock and PostgreSQL/hybrid

With authorized AWS access and synthetic-only input:

```powershell
$env:LLM_PROVIDER = "bedrock"
$env:AWS_REGION = "ap-southeast-2"
$env:BEDROCK_MODEL_ID = "amazon.nova-lite-v1:0"
$env:BEDROCK_MAX_OUTPUT_TOKENS = "1024"
# Credentials come from the standard AWS chain, e.g. AWS_PROFILE.
```

Hybrid retrieval additionally requires PostgreSQL 17 with pgvector, migrations, and live embeddings:

```powershell
$env:DOCUMENT_STORE = "postgres"
$env:DATABASE_URL = "postgresql+psycopg://user:password@127.0.0.1:5434/skillbridge"
$env:RETRIEVAL_MODE = "hybrid"
$env:EMBEDDING_LIVE_EXECUTION_ENABLED = "true"
cd backend
python -m alembic upgrade head
```

Bedrock calls transmit extracted document text or retrieved excerpts to AWS and can incur charges. Missing/invalid credentials return a sanitized `502`; there is no mock fallback. `BEDROCK_MAX_OUTPUT_TOKENS` defaults to 4096 in code; `backend/.env.example` sets 1024 for the documented pilot. The provider makes one SDK attempt; token-limit or incomplete responses fail rather than returning a partial analysis. See [docs/rag.md](docs/rag.md), [docs/evaluation.md](docs/evaluation.md), and [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md).

## Docker Compose (local)

```bash
cp .env.example .env
# Replace the local-only passwords in .env; .env is ignored by Git.
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.local.yml ps
```

Open `http://localhost:8080`. Caddy routes `/api/*` to FastAPI; PostgreSQL and Redis stay on an internal network; named volumes survive `docker compose down`. Defaults are mock provider, lexical retrieval, no AWS calls.

| Task | Command |
| --- | --- |
| Check health | `curl http://localhost:8080/api/health` and `curl http://localhost:8080/api/ready` |
| Follow backend logs | `docker compose -f docker-compose.yml -f docker-compose.local.yml logs -f backend` |
| Run migrations | `docker compose -f docker-compose.yml -f docker-compose.local.yml run --rm migrate` |
| Stop without deleting data | `docker compose -f docker-compose.yml -f docker-compose.local.yml down` (avoid `-v` unless you intend to erase volumes) |

**Docker development-identity limitation:** `X-Development-User` is accepted only from a direct loopback peer. The browser UI loads through Caddy, but owner-scoped upload/analysis/chat calls return `403` until a real OIDC provider is configured. This security behavior is intentional and was not weakened for Docker. Bedrock is opt-in via `docker-compose.bedrock.yml` with a read-only AWS config mount; see [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md) for credentials, IAM policy, troubleshooting, and the unverified AWS ECS/RDS/ElastiCache/S3/CloudFront preparation guide.

## Synthetic demo workflow

All committed demo files are fictional and live in `demo-data/`. Use only synthetic data for live-provider experiments unless you have explicit approval for real data.

1. Start backend and frontend in mock mode as above.
2. Upload `demo-data/sample-resume.txt` as the resume.
3. Upload `demo-data/sample-job.txt` and then `demo-data/sample-job-2.txt` one at a time. Both jobs remain available and selectable.
4. Select the resume and `sample-job.txt`, then click **Analyze selected job**.
5. In mock mode the result is labelled **LOCAL MOCK PREVIEW** and shows literal shared-word comparisons with **no numeric score**. Review the mock disclosure; this demonstrates workflow and UI, not AI quality.
6. Select `sample-job-2.txt` and analyze again. Changing the selection clears stale results and chat.
7. Ask a grounded question after analysis, for example:
   - "Which required skills have no supporting evidence?"
   - "Compare my FastAPI experience with this job's backend requirements."
   - "What should I improve for this role?"
8. In mock mode, chat is explicitly labelled illustrative and returns no citations. In AI/hybrid mode, the UI shows retrieval metadata, cited excerpts (badged), full retrieved excerpts, and abstention when evidence is insufficient.
9. Delete a document via the confirmation dialog; affected selections, results, and chat state clear. In memory mode, restarting the backend empties the document list; PostgreSQL mode preserves it.

## API summary

FastAPI serves interactive docs at `http://127.0.0.1:8000/docs` in development.

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Liveness |
| `GET /api/ready` | Storage/Redis readiness |
| `POST /api/documents/resume` | Upload one resume |
| `POST /api/documents/jobs` | Upload one job description |
| `GET /api/documents` | List owner-scoped documents |
| `DELETE /api/documents/{id}` | Delete document and invalidate affected analyses |
| `GET /api/documents/{id}/indexing` | Indexing status for an owned document |
| `POST /api/documents/{id}/indexing/retry` | Retry indexing for an owned document |
| `POST /api/analysis/{job_id}?resume_id={resume_id}` | Run structured analysis |
| `POST /api/chat` | Ask a grounded question about the selected pair |

Errors distinguish `401/403` authentication, `404` missing/wrong-owner/wrong-type documents, `409` stale/mismatched analysis or indexing conflict, `413/415/422` upload/validation, `429` rate limit, `502` provider or invalid model output, `503` storage/retrieval/rate-limit unavailability, and generic `500`.

## Testing and validation

Run backend commands from `backend` and frontend commands from `frontend`.

```powershell
# Backend
..\.venv\Scripts\python.exe -m pytest -q
..\.venv\Scripts\python.exe -m ruff check .
..\.venv\Scripts\python.exe -m mypy app
..\.venv\Scripts\python.exe -m scripts.evaluate_benchmark
..\.venv\Scripts\python.exe -m scripts.evaluate_retrieval
..\.venv\Scripts\python.exe -m scripts.evaluate_chat

# Frontend
npm.cmd run lint
npm.cmd run typecheck
npm.cmd test
npm.cmd run build

# Compose configuration validation
docker compose --env-file deploy/.env.example -f docker-compose.yml config -q
docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.local.yml config -q
```

Latest local validation for this cleanup (2026-12-15):

| Check | Result |
| --- | --- |
| Backend `pytest -q` offline | **742 passed, 66 skipped** (opt-in PostgreSQL/pgvector and Redis integration tests skipped) |
| Backend `ruff check .` | All checks passed |
| Backend `mypy app` | Success, 25 source files |
| Deterministic evaluations | Benchmark 18 arithmetic cases PASS; retrieval 12-case fixture; chat 5/5 contract cases |
| Frontend `npm test` | **39 passed, 0 failed** |
| Frontend lint / typecheck / production build | Passed |
| Compose config validation | Production-like and local configs valid |

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) has five jobs: offline backend checks and evaluation scripts; PostgreSQL 17/pgvector and Redis integration tests with migrations and a zero-skip guard (earlier local pass recorded **808 passed, 0 skipped**); frontend lint/typecheck/tests/build; Docker Compose validation, image builds, non-root checks, and container smoke tests; dependency audits (`pip-audit`, `npm audit --audit-level=high`) and a gitleaks working-tree secret scan. No job requires AWS credentials or calls Bedrock.

The evaluation scripts test deterministic application behaviour against fixed inputs or hand-assigned vectors. They do **not** measure LLM classification accuracy, recommendation quality, semantic entailment, hallucination rate, or live retrieval quality. The bounded historical live Bedrock runs are documented in [docs/evaluation.md](docs/evaluation.md), [docs/LIVE_RELIABILITY_REMEDIATION.md](docs/LIVE_RELIABILITY_REMEDIATION.md), and [docs/evidence/live-demo/README.md](docs/evidence/live-demo/README.md).

## Limitations and future work

- **Mock mode is not AI.** It shows literal word overlap, no numeric score, and illustrative chat; it cannot assess skills, gaps, or suitability.
- **Live model quality is not generally measured.** Historical bounded runs on synthetic text verified integration, grounding paths, citations, abstention, and failure handling; they are not a general accuracy or semantic-entailment benchmark. Conflicting evidence handling is weak (retrieval can miss the contradictory passage).
- **Citation validation is membership + anchor/scope checks, not entailment.** Human review remains required.
- **Retrieval has known bounds.** Lexical retrieval misses synonyms; the vector-only ceiling (`0.75`) can still admit topically similar non-supporting passages and miss paraphrases above the ceiling. The deterministic absence search remains the authority for absence claims.
- **Extraction is best-effort.** PDF layout and DOCX table reconstruction are heuristic; OCR is not supported; no malware scanning.
- **Memory mode is process-local.** Restarting the backend clears documents and analyses. PostgreSQL mode persists them and was verified against PostgreSQL 17/pgvector in integration tests.
- **No hosted OIDC tenant or real-user login** has been exercised; auth is verified by unit tests with mock JWKS.
- **No production deployment, AWS provisioning, load/soak/concurrency test, backup/restore drill, metrics/tracing, dashboards, alerting, or cost attribution.**
- **Scaling gaps:** synchronous upload/analysis and one provider embedding request per chunk, no batch embedding/backfill/re-embedding job, exact pgvector scan with no ANN index, no background workers or queue.
- **Not implemented:** MCP, agents, autonomous tool execution, LangChain/LangGraph migration, salary/market data.

Planned next steps: a human-labelled evaluation set with tracked criteria, asynchronous embedding/backfill and analysis workers, ANN indexing once filtered scans grow, shared observability and cost attribution, hosted OIDC validation with a real IdP, and a verified deployment with backup/restore and load-test evidence.

## Screenshots and evidence

Committed screenshots are historical evidence, not fabricated outputs:

- **Mock-mode browser journey** (2026-12-08 baseline `3155a84`): [docs/evidence/m4a4/screenshots/](docs/evidence/m4a4/screenshots/) — 21 screenshots covering upload, multi-job retention, mock analysis/chat labels, delete confirmation, forced errors, keyboard focus, and memory-mode restart recovery, with supporting logs and transcripts in `docs/evidence/m4a4/`. They demonstrate the workflow, not live AI.
- **Live Bedrock browser capture** (2026-12-14, synthetic data, Nova Lite + Titan V2 in `ap-southeast-2`): [docs/evidence/live-demo/README.md](docs/evidence/live-demo/README.md) — genuine screenshots and logs of live analysis, hybrid retrieval citations, abstention, and a provider error. This is historical evidence and was not re-run or re-captured in this cleanup; the static notice in those screenshots predates the mode-neutral UI copy.
- **Live pilot and calibration evidence** (2026-12-10/14, synthetic text only): `docs/evidence/rag-pilot-ledger.json`, `docs/evidence/vector-threshold-calibration.json`, `docs/evidence/calibration-run.log`, `docs/evidence/live-demo/live-benchmark-*.json`, `docs/evidence/live-demo/live-reliability-2026-12-14.json`.

If you later author a live-mode screenshot or demo, use only the synthetic `demo-data` files, record the date/model/region and "synthetic input only", and never commit credentials or account identifiers.

## Technical documentation

- [docs/INTERVIEW_TECHNICAL_WALKTHROUGH.md](docs/INTERVIEW_TECHNICAL_WALKTHROUGH.md) — product explanations, request flows, architecture, engineering decisions, FDE Q&A.
- [docs/rag.md](docs/rag.md) — retrieval, embeddings, hybrid ranking, grounded responses, limitations.
- [docs/embedding-orchestration.md](docs/embedding-orchestration.md) — embedding operations, retries, concurrency.
- [docs/evaluation.md](docs/evaluation.md) — offline datasets, metrics, historical live pilot, calibration.
- [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md) — local Docker runbook, Bedrock credentials/IAM, AWS deployment preparation.
- [deploy/aws/README.md](deploy/aws/README.md) — existing EC2/CloudFront demo deployment assets and procedure.
- [docs/CI_CD.md](docs/CI_CD.md) — workflow jobs, permissions, local reproduction, scanner limitations.
- [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md) — readiness matrix, security/operational gaps, prerequisites.
- [docs/LIVE_RELIABILITY_REMEDIATION.md](docs/LIVE_RELIABILITY_REMEDIATION.md) — live citation/grounding failure root causes and bounded repair.
- [docs/INTERVIEW_SCREENING_READINESS.md](docs/INTERVIEW_SCREENING_READINESS.md) — historical 2026-12-14 screening audit.
- [docs/m4a-verified-synthetic-demo-path.md](docs/m4a-verified-synthetic-demo-path.md) — historical M4a specification and mock-mode journey evidence.
- [docs/ENGINEERING_QUALITY_REVIEW.md](docs/ENGINEERING_QUALITY_REVIEW.md) — 2026-12-15 engineering quality findings and fixes.
- [docs/QUALITY_BASELINE.md](docs/QUALITY_BASELINE.md) — pre-change baseline record.
- [docs/ai-usage-log.md](docs/ai-usage-log.md) — evidence-based AI usage log.
