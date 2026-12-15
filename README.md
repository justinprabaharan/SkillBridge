# SkillBridge AI

SkillBridge AI is a candidate-facing resume-to-job analysis assistant. A user uploads one resume and one or more job descriptions, selects a job, and asks for a structured comparison. The application identifies the job's requirements, looks for supporting evidence in the resume, separates demonstrated from missing evidence, computes a transparent alignment score, and answers follow-up questions grounded in the two selected documents.

The problem it addresses is narrower than "career advice". Job seekers need a fast, inspectable answer to: *which parts of this job description does my resume actually support, which parts have no supporting evidence, and what should I improve?* The application is deliberately **not** a hiring or rejection tool, and its score is not a probability of being hired.

Built as an assignment submission for **Option 4: Career Intelligence Assistant**, then extended with authentication, PostgreSQL persistence, hybrid retrieval, and deployment assets.

---

## Status at a glance

Everything below distinguishes what was verified, what is implemented but unverified, and what is simulated or planned.

| Capability | State |
| --- | --- |
| Upload resume/job PDF, DOCX, UTF-8 TXT; extract, normalize, chunk with provenance | **Verified locally** (offline tests) |
| Validation and structure-aware chunking (PDF reading order, DOCX tables, TXT headings) | **Verified locally** (offline tests) |
| One resume, multiple retained jobs, selection and re-analysis workflow | **Verified in a recorded browser run** (mock mode, [evidence](docs/evidence/m4a4/journey-run.log)) |
| Deterministic mock provider and clearly labelled mock preview | **Verified locally** and in the browser run |
| Bedrock Runtime Converse provider (Amazon Nova Lite) for structured analysis | **Verified in a recorded live run** on synthetic text, 2026-12-10 ([ledger](docs/evidence/rag-pilot-ledger.json)); not re-run during this documentation pass |
| Structured requirements, evidence references, deterministic weighted scoring | **Verified locally** with canned provider output; live classification quality **not measured** |
| Grounded chat with citations, source-scope checks, abstention | **Verified locally**; one bounded live run on synthetic text |
| BM25 lexical retrieval scoped to selected documents | **Verified locally** |
| Hybrid BM25 + pgvector retrieval (Titan Text Embeddings V2) | **Verified locally** with deterministic hand-assigned vectors and real PostgreSQL 17/pgvector integration tests (2026-12-15); live Titan path exercised in the recorded 2026-12-10 pilot |
| PostgreSQL document, analysis and revision persistence | **Verified locally** against PostgreSQL 17/pgvector, including migrations and integration tests (2026-12-15) |
| OIDC/JWT authentication and owner-scoped data | **Unit-tested locally** against a mock JWKS; no hosted identity provider was exercised |
| Distributed Redis rate limiting | **Verified locally** with unit tests and a real Redis 7 instance (2026-12-15) |
| React/Vite frontend workflow, accessibility, delete confirmation, error states | **Verified in a recorded headless-browser run** (mock mode) |
| Docker Compose local stack | **Verified locally with Docker on 2026-12-15** (build, health, connectivity, persistence, migrations); AWS deployment remains unverified |
| MCP, multi-agent orchestration, autonomous tool use, salary/market data | **Not implemented** (and not claimed) |

The recorded live run is historical evidence, not a reproducible offline check. It used fictional `demo-data` documents only. No live AWS call was made during this cleanup.

---

## Reviewer demo (start here)

This is the shortest safe path for a reviewer. It uses **mock mode** and needs no AWS account, credentials, network access, PostgreSQL, or Redis.

### 1. Start the backend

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

The launcher binds `127.0.0.1:8000` and disables proxy-header processing. From `backend`, `GET http://127.0.0.1:8000/api/health` and `/api/ready` should return `200`.

### 2. Start the frontend

In a second PowerShell window:

```powershell
cd frontend
npm.cmd install
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --port 5173 --strictPort
```

Open `http://127.0.0.1:5173`.

### 3. Load the synthetic data

Upload these three files from `demo-data/`:

- `sample-resume.txt` as the resume
- `sample-job.txt` as the first job
- `sample-job-2.txt` as the second job

Upload the jobs one at a time. Both remain selectable.

### 4. Run the analysis

Select the resume and `sample-job.txt`, then click **Analyze selected job**. Select `sample-job-2.txt` and analyze again. The previous result clears when the selection changes.

In mock mode the result is labelled **LOCAL MOCK PREVIEW** and shows a literal word-overlap comparison with **no numeric score**. That is intentional. Mock mode demonstrates the workflow and UI, not AI quality.

### 5. Inspect evidence, gaps, and scoring

In an AI-mode result, the UI groups requirements into:

- **Fully demonstrated** — cited resume text supports the requirement.
- **Partially demonstrated** — evidence is limited (for example a skills list or personal project).
- **No supporting resume evidence** — no evidence was found; this does not prove the candidate lacks the skill.

Each requirement shows its weight and the cited source. The score is computed in Python as `100 * sum(weight * match_value) / sum(weight)`, with required = 2, preferred = 1, full = 1, partial = 0.5, missing = 0. The score is a resume–job alignment percentage, not a hiring probability.

### 6. Use grounded chat

After analysis, ask a question under the selected job, for example:

- "Which required skills have no supporting evidence?"
- "Compare my FastAPI experience with this job's backend requirements."
- "What should I improve for this role?"

Chat retrieves excerpts from only the selected resume and job, cites the chunks it used, and abstains when evidence is insufficient. In mock mode the answer is explicitly labelled as an illustrative preview and citations are empty.

### 7. What is deterministic or simulated in this demo

- The provider is `mock`: no model is called, no score is produced, and chat is a preview, not an answer.
- Retrieval is deterministic BM25 over the local chunks.
- Storage is in process memory by default; restarting the backend clears documents and analyses. The UI says so.
- The browser evidence in [docs/evidence/m4a4](docs/evidence/m4a4) was captured in this mode.

### 8. Optional: configure the real Bedrock provider

Only with authorized AWS access, approved synthetic-only input, and an explicit budget decision:

```powershell
$env:LLM_PROVIDER = "bedrock"
$env:AWS_REGION = "ap-southeast-2"
$env:BEDROCK_MODEL_ID = "amazon.nova-lite-v1:0"
$env:BEDROCK_MAX_OUTPUT_TOKENS = "1024"
# Credentials come from the standard AWS chain, e.g. AWS_PROFILE.
```

Hybrid retrieval additionally requires PostgreSQL/pgvector and a live embedding model:

```powershell
$env:DOCUMENT_STORE = "postgres"
$env:DATABASE_URL = "postgresql+psycopg://user:password@127.0.0.1:5434/skillbridge"
$env:RETRIEVAL_MODE = "hybrid"
$env:EMBEDDING_LIVE_EXECUTION_ENABLED = "true"
```

Apply migrations from `backend` with `alembic upgrade head`. See [Bedrock configuration](#bedrock-configuration) and [docs/rag.md](docs/rag.md).

### 9. What a successful live analysis looks like

A genuine AI-mode analysis shows:

- a numeric alignment score and the label **YOUR RESULTS** / **Resume-job alignment**;
- requirements with `mode = "ai"`, weights, classifications, and evidence references;
- cited resume excerpts, not just a word-overlap preview;
- chat answers with `cited_chunk_ids` and citation badges.

Mock mode never shows a numeric score. If a screenshot or response shows a score, it is not the mock provider.

### 10. No genuine AI-mode screenshot is included

All committed screenshots are from the recorded **T0 mock-mode** browser journey. No screenshot is presented as proof of live Bedrock output. To capture one safely when a developer authorizes a Bedrock session:

1. Use only `demo-data/sample-resume.txt`, `sample-job.txt`, and `sample-job-2.txt`.
2. Start the backend and frontend as above with `LLM_PROVIDER=bedrock`, the approved region and model, and a synthetic-only input decision.
3. Upload the three files, analyze each job, and ask one grounded question.
4. Capture the result header showing a numeric score, at least one evidence citation, and the chat citation badge.
5. Store the image under `docs/evidence/` and label it with the run date, model ID, region, and "synthetic input only". Record the request ID and observed token usage if available.

Do not fabricate this screenshot, and do not commit credentials or account identifiers.

---

## How the application works

1. **Ingestion.** Uploads are validated by extension, size, and content. PDFs are read with PyMuPDF in reading order; DOCX paragraphs and tables are traversed in order; TXT must be strict UTF-8. Text is normalized and split into page- and section-aware chunks with sequence, version, page, section, block type, and source offsets.
2. **Selection.** The frontend loads the document list, lets the user choose one resume and one job, and clears stale results when either selection changes.
3. **Analysis.** `POST /api/analysis/{job_id}?resume_id={resume_id}` sends the selected resume and job to the provider with a schema-constrained prompt. The provider returns requirements, classifications, explanations, and evidence references. Python validates the output, resolves evidence against the resume chunks, and computes the score.
4. **Review.** The UI groups requirements by classification, shows evidence and gaps, and displays the weighted score.
5. **Chat.** `POST /api/chat` accepts the selected IDs, the question, and the complete validated analysis. The server retrieves evidence from only those two documents, builds a grounded prompt, validates the structured answer, checks citations, and abstains when evidence is insufficient.

### Architecture

```mermaid
flowchart LR
    U[Browser: React + Vite] -->|HTTPS / JSON| A[FastAPI API]
    A --> I[Ingestion and chunking]
    A --> R[Retrieval: BM25 or hybrid]
    A --> P[Provider boundary]
    A --> S[Deterministic scoring]
    A --> V[Schema and citation validation]
    P --> M[Mock provider]
    P --> B[Amazon Bedrock: Nova Lite]
    R --> D[(PostgreSQL + pgvector)]
    R --> C[In-memory chunks]
    A --> X[(PostgreSQL documents, analyses, revisions)]
    A --> L[Redis rate limiter]
    A --> O[OIDC / JWT verification]
```

The API is layered as routes → services → repositories/providers. Routes parse input, call one service, and map errors to HTTP. Provider and storage boundaries are small protocols so the offline tests can use fakes. Prompts live in `backend/app/prompts.py` and are versioned; routes contain no prompt text.

Key modules:

| Concern | Location |
| --- | --- |
| API routes, lifecycle, error mapping | `backend/app/main.py` |
| Settings and production validation | `backend/app/config.py` |
| Ingestion and chunking | `backend/app/ingestion.py` |
| Analysis and evidence resolution | `backend/app/analysis.py` |
| Deterministic score | `backend/app/scoring.py` |
| Retrieval and hybrid fusion | `backend/app/retrieval.py` |
| Grounded chat | `backend/app/chat.py` |
| Question focus and absence coverage | `backend/app/completeness.py` |
| Prompt versions and construction | `backend/app/prompts.py` |
| Provider boundary | `backend/app/providers.py` |
| Embeddings | `backend/app/embeddings.py` |
| Analysis/revision persistence | `backend/app/analysis_state.py` |
| PostgreSQL catalog | `backend/app/catalog.py` |
| OIDC/JWT verification | `backend/app/auth.py`, `backend/app/identity.py` |
| Frontend workflow | `frontend/src/main.tsx`, `frontend/src/api.ts` |

---

## AI analysis pipeline

### Providers and models

Only two LLM provider modes exist:

| Mode | Provider | Model | Behavior |
| --- | --- | --- | --- |
| `mock` (default) | `MockProvider` | none | Deterministic literal comparison; no AI, no score, no reliable answers |
| `bedrock` | `BedrockProvider` via boto3 Converse | `amazon.nova-lite-v1:0` in the documented configuration | Structured analysis and grounded chat; requires AWS credentials, model access, and network |

Embeddings use `amazon.titan-embed-text-v2:0` with 1024 dimensions and `normalize=true`. There is no Anthropic, OpenAI, or other LLM provider implementation in the current tree. The model IDs are configuration values, not hard claims of availability in every account or region.

### Prompt construction and context selection

- The analysis prompt (`skillbridge-analysis-v1`) sends the complete selected resume and job text plus chunk-addressed resume metadata. It instructs the model to treat both documents as untrusted data, extract only requirements that appear in the job, cite resume evidence by chunk ID and chunk-local offsets, and never infer years of experience or professional status.
- The chat prompt (`skillbridge-grounding-v8`) sends the question, the validated analysis, retrieved excerpts, and a server-computed `source_search` block describing which question terms occur in the complete selected documents. The complete documents are not sent to the chat model.
- Chat sends at most three excerpts per document, each at most 900 characters, plus the question capped at 2,000 characters.
- Prompts are JSON payloads with version strings. Uploaded text is labelled as data; prompt injection is treated as an input risk, not eliminated.

### Schema validation and versioning

Model output is untrusted. Analysis and chat responses must match strict Pydantic schemas with `extra="forbid"`. Malformed, empty, duplicate, unknown-field, or ungrounded output fails with a sanitized `502`; there is no automatic mock fallback. Chat claims must cite chunk IDs that are present in the retrieved evidence. The application records prompt and chunker versions so behavior changes are visible.

### Evidence grounding and scoring

- Every AI requirement contains `skill`, `normalized_skill`, `importance`, `description`, `classification`, `evidence`, `explanation`, and a source reference or null evidence.
- Evidence references are resolved against the selected resume's canonical chunks. Quotes must be verbatim; invalid document IDs, unknown chunks, invalid offsets, or unsupported evidence reject the whole analysis.
- Python computes the score. The model never produces the numeric score.
- Missing evidence does not mean the candidate lacks the skill. Skills-list and personal-project evidence is treated as partial, not proof of professional work.
- Membership validation proves that a citation exists in retrieved evidence; it does not prove semantic entailment. A human must review the result.

### Abstention and absence handling

Chat abstains when final evidence is empty or uncertain. An absence claim ("not explicitly listed") is accepted only when deterministic search of the complete selected job document confirms the term is absent, the term was explicitly requested as a job-side term, and the wording avoids definitive absence ("not required", "no equivalent"). For comparisons, each side is searched only for its own terms. This is a guardrail, not a semantic theorem prover.

---

## RAG architecture and retrieval decisions

The default retrieval mode is **BM25 lexical ranking** over the selected documents. It needs no embedding model or vector service and is deterministic. Its weakness is synonyms and paraphrase.

The optional **hybrid mode** adds pgvector cosine search over Titan embeddings stored in PostgreSQL, fused with BM25 using Reciprocal Rank Fusion. A vector-only candidate is eligible only below a calibrated cosine-distance ceiling of `0.75`. Lexical candidates are always eligible. The deterministic absence search remains the authority for saying a term is absent; a top-k or vector miss never proves absence.

Why this design:

- Retrieval is already scoped to one resume and one job, so a local lexical ranker is often sufficient.
- RRF needs no score calibration between BM25 scores and cosine distances.
- Exact vector search is fast at pilot scale; an ANN index is deferred until filtered scans grow.
- Hybrid mode requires `DOCUMENT_STORE=postgres` and `EMBEDDING_LIVE_EXECUTION_ENABLED=true`; settings validation rejects incomplete combinations.

Deep detail, including embedding persistence, indexing status/retry, fusion, metadata, and known limitations, is in [docs/rag.md](docs/rag.md). Evaluation results are in [docs/evaluation.md](docs/evaluation.md).

---

## Authentication, authorization, and security

- **Development/test:** `X-Development-User` is accepted only in `ENVIRONMENT=development` or `test`, only over a direct loopback peer connection, and only when forwarding headers are absent. It is spoofable and is **not authentication**.
- **Outside development:** every API route requires a verified OIDC bearer token. Cognito access tokens are validated against the issuer JWKS with signature, `iss`, `exp`, `nbf`, `iat`, `token_use=access`, `client_id`, and `sub` checks. Generic OIDC validates signature, `iss`, `aud`, and time claims. ID tokens are not accepted as API access tokens. Missing configuration fails closed.
- **Owner isolation:** every document, indexing, analysis, chat, and delete route derives the owner from the verified identity. Unknown, wrong-owner, and wrong-type document IDs return `404`. Retrieval SQL filters by owner, active document, and current version.
- **Upload safety:** extension allowlist, per-file size limit, request-size limit, PDF page limit, DOCX expanded-size and entry limits, extracted-text limit, and strict TXT decoding. PDF/DOCX extraction is best-effort; OCR is not supported.
- **Rate limiting:** per-user and per-IP sliding windows for upload, analysis, chat, and anonymous traffic. Redis is required in production and fails closed on outage.
- **Production validation:** `ENVIRONMENT=production` refuses to start without a live provider, PostgreSQL, Redis, HTTPS CORS allowlist, positive rate limits, OIDC, and disabled development identity.
- **Logging:** provider logs include request ID, model ID, latency, token counts, and outcome; prompt text, document text, bearer tokens, and JWTs are not logged.
- **Headers:** the nginx image sets CSP, HSTS, `X-Content-Type-Options`, `Referrer-Policy`, frame protection, and `Permissions-Policy`.

The frontend performs Authorization Code + PKCE (S256) with random `state`, verifier, and `nonce` when OIDC is configured. Tokens live in `sessionStorage` and are cleared on sign-out or `401`. No client secret is stored.

No hosted identity provider, real-user tenant, penetration test, or compliance certification is claimed.

---

## Local setup

### Prerequisites

- Python 3.13 (the repository was verified with 3.13.3)
- Node.js 22.13 or newer within the Node 22 major version, and npm 10 (verified for the CI/Docker image with Node 22.13; local verification here used v22.12.0 / 10.9.0, which is below the minimum for the current ESLint 10 toolchain)
- No AWS account for mock mode; no PostgreSQL or Redis for the default configuration

### Backend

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

On macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements-dev.txt
cd backend
export LLM_PROVIDER=mock ENVIRONMENT=development CORS_ORIGINS=http://127.0.0.1:5173
python -m app.dev_server --reload
```

`LLM_PROVIDER=mock` is the default and does not construct an AWS client. Run the backend from `backend` so `.env` is loaded; process environment variables override the file.

### Frontend

```powershell
cd frontend
npm.cmd install
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --port 5173 --strictPort
```

The frontend sends `X-Development-User: development-user` in development. Set `VITE_API_BASE_URL` before starting Vite; it is embedded at build time.

### Configuration files

- `backend/.env.example` documents backend settings. It enables mock mode and includes a development-only Bedrock example.
- `frontend/.env.example` documents browser configuration. Clearing the OIDC values switches the frontend to the loopback development identity.
- `deploy/.env.example` documents the Compose pilot stack. Never commit a filled `.env`.

### PostgreSQL (optional)

Set `DOCUMENT_STORE=postgres` and `DATABASE_URL`, then apply migrations from `backend`:

```powershell
alembic upgrade head
```

In PostgreSQL mode, documents, analyses, and document-revision counters are durable and shared across workers. In the default memory mode they are process-local and disappear on restart. The browser evidence explicitly tests the memory-mode loss path.

---

## Docker Compose (local)

Prerequisites: Docker Desktop / Docker Engine with Compose v2.24+.

```bash
cp .env.example .env
# Replace the two local passwords; .env is ignored by Git.
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.local.yml ps
```

Open **http://localhost:8080**. The edge routes `/api/*` to FastAPI, PostgreSQL and Redis stay internal, and the database volume survives `docker compose down`. Defaults are mock provider, lexical retrieval, and no AWS calls.

| Task | Command |
| --- | --- |
| Follow backend logs | `docker compose -f docker-compose.yml -f docker-compose.local.yml logs -f backend` |
| Check health | `curl http://localhost:8080/api/health` and `/api/ready` |
| Run migrations manually | `docker compose -f docker-compose.yml -f docker-compose.local.yml run --rm migrate` |
| Stop without deleting data | `docker compose -f docker-compose.yml -f docker-compose.local.yml down` (never add `-v` unless you intend to erase volumes) |
| Run tests | Backend: `cd backend && python -m pytest -q`; frontend: `cd frontend && npm test && npm run build` |

Bedrock is opt-in and requires authorized credentials. The recommended local method mounts `~/.aws` read-only:

```bash
AWS_DIR="$HOME/.aws" AWS_PROFILE=skillbridge-dev \
  docker compose -f docker-compose.yml -f docker-compose.local.yml \
    -f docker-compose.bedrock.yml up -d backend proxy
```

No key is baked into an image or committed. Missing credentials produce the existing sanitized `502`; there is no mock fallback. The IAM policy, short-lived-credential alternative, troubleshooting, and the AWS ECS/RDS/ElastiCache/S3/CloudFront preparation guide are in [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md).

**Docker limitation:** development identity is accepted only from a direct loopback peer. The browser UI loads, but owner-scoped calls need real OIDC unless tested from inside the backend container. This security behavior was not weakened for Docker.

### Common Docker issues

- **Port 8080 in use:** stop the conflicting process or change the local published port in `docker-compose.local.yml`.
- **`POSTGRES_PASSWORD is required`:** copy `.env.example` to `.env` before running Compose.
- **Backend unhealthy:** inspect `docker compose -f docker-compose.yml -f docker-compose.local.yml logs backend`; the database must be healthy and migrations must exit 0.
- **Browser calls return 403:** expected without OIDC because of the loopback-only development identity rule (see above).
- **Changing frontend API/OIDC values:** rebuild the frontend image; Vite embeds them at build time.

---

## API summary

FastAPI serves interactive docs at `http://127.0.0.1:8000/docs` in development.

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Liveness |
| `GET /api/ready` | Storage readiness |
| `POST /api/documents/resume` | Upload one resume |
| `POST /api/documents/jobs` | Upload one job |
| `GET /api/documents` | List owner-scoped documents |
| `DELETE /api/documents/{id}` | Delete a document and invalidate affected analyses |
| `GET /api/documents/{id}/indexing` | Embedding/indexing status |
| `POST /api/documents/{id}/indexing/retry` | Retry indexing for an owned document |
| `POST /api/analysis/{job_id}?resume_id={resume_id}` | Run structured analysis |
| `POST /api/chat` | Ask a grounded question about the selected pair |

Analysis and chat require the selected documents to belong to the caller and to match the expected type. Missing analysis returns `422`; stale, altered, or mismatched analysis returns `409` and requires re-analysis. Provider or invalid-output failures return a sanitized `502`. The full request/response contracts are in [docs/m4a-verified-synthetic-demo-path.md](docs/m4a-verified-synthetic-demo-path.md) (historical baseline) and the OpenAPI schema at `/openapi.json`.

---

## Testing and quality gates

### Commands (run from `backend` unless noted)

```powershell
python -m pytest -q
python -m ruff check .
python -m mypy app
python -m scripts.evaluate_benchmark
python -m scripts.evaluate_retrieval
python -m scripts.evaluate_chat
```

```powershell
cd frontend
npm.cmd run lint
npm.cmd run typecheck
npm.cmd test
npm.cmd run build
```

Runtime requirements are in `backend/requirements.txt`; development and test tools
(`ruff`, `mypy`, `pytest`) are in `backend/requirements-dev.txt`, so the
production image does not include them. Install the dev file for local work.

### Current results

Recorded during this engineering pass on the working tree (2026-12-15):

| Check | Result |
| --- | --- |
| Backend `pytest -q` (offline) | **742 passed, 66 skipped** |
| Backend `pytest -q -rs` with PostgreSQL 17/pgvector and Redis | **808 passed, 0 skipped** |
| Backend `ruff check .` | **All checks passed** |
| Backend `mypy app` | **Success: no issues found in 25 source files** |
| Frontend `npm run lint` | **Passed** (ESLint) |
| Frontend `npm run typecheck` | **Passed** |
| Frontend `npm test` | **36 passed, 0 failed** |
| Frontend `npm run build` | Type-check and Vite build succeeded |
| `evaluate_benchmark` | **18** deterministic score-arithmetic cases, status PASS |
| `evaluate_retrieval` | 12 synthetic cases; 7 scored; offline hand-assigned vectors |
| `evaluate_chat` | **5/5** structured-chat contract cases |
| `pip-audit` / `npm audit` | **No known vulnerabilities** / **0 vulnerabilities** |

The 66 skipped offline tests are opt-in integration tests that require a disposable PostgreSQL/pgvector or Redis service and explicit opt-in configuration. CI now runs them with real service containers and fails if any test is skipped. No live Bedrock, AWS, or hosted OIDC test is part of CI.

A real local backend process was also started with the documented mock command on 2026-12-14: `/api/health` and `/api/ready` returned `200`, all three `demo-data` files uploaded (7, 6, and 3 chunks), both analyses returned `mode = "mock"` with `alignment_score = null`, chat returned retrieved evidence with no citations, and delete returned `204`.

The evaluation scripts test application behavior against fixed inputs or hand-assigned vectors. They do **not** measure LLM classification accuracy, recommendation quality, semantic entailment, hallucination rate, or live retrieval quality. See [docs/evaluation.md](docs/evaluation.md) for datasets, results, and limitations.

### CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on pull requests and pushes to `main` with `contents: read` permissions. It has five jobs: offline backend checks and evaluation scripts; PostgreSQL 17/pgvector and Redis integration tests with migrations and a zero-skip guard; frontend lint, type check, tests and production build; Docker Compose validation, image builds, non-root checks and container smoke tests; and dependency audits plus a gitleaks secret scan. It requires no AWS credentials, calls no Bedrock endpoint, publishes no images and uses no paid GitHub features. See [docs/CI_CD.md](docs/CI_CD.md).

---

## Evaluation evidence

The repository contains deterministic, offline evaluation sets with explicit expected results:

- **18 analysis score-arithmetic cases** in `backend/tests/fixtures/analysis_evaluation.json`.
- **10 golden analysis cases** in `backend/tests/fixtures/analysis_golden.json`, including professional, personal-project, skills-only, missing-evidence, mixed, weighted, injected-resume, unsupported-requirement, and malformed-output cases.
- **12 retrieval cases** in `backend/tests/fixtures/retrieval_golden.json`, including exact and semantic matches, conflicting evidence, owner/version isolation, irrelevant queries, unindexed documents, and unsupported lexical overlap.
- **5 structured-chat contract cases** in `backend/tests/fixtures/chat_golden.json`.

These sets cover the assignment-relevant scenarios: strong matches, partial matches, missing evidence, irrelevant resume content, conflicting requirements, and insufficient evidence. They are deliberately separated into:

- deterministic scoring/retrieval behavior (no model), and
- fixed-output contract checks for schema, citations, abstention, and prompt framing.

They are **not** a human-labelled model-quality benchmark. No accuracy, hallucination, or entailment metric is claimed. A larger human-labelled set remains future work.

Historical evidence files:

- [docs/evidence/chat-evaluation.log](docs/evidence/chat-evaluation.log) — 5/5 contract cases.
- [docs/evidence/retrieval-evaluation-after-fix.log](docs/evidence/retrieval-evaluation-after-fix.log) — retrieval results.
- [docs/evidence/calibration-run.log](docs/evidence/calibration-run.log) and [docs/evidence/vector-threshold-calibration.json](docs/evidence/vector-threshold-calibration.json) — historical live Titan threshold calibration.
- [docs/evidence/rag-pilot-ledger.json](docs/evidence/rag-pilot-ledger.json) — bounded 2026-12-10 live synthetic pilot ledger.

---

## Bedrock configuration

The documented pilot configuration is:

```text
LLM_PROVIDER=bedrock
AWS_REGION=ap-southeast-2
BEDROCK_MODEL_ID=amazon.nova-lite-v1:0
BEDROCK_MAX_OUTPUT_TOKENS=1024
BEDROCK_TIMEOUT_SECONDS=30
BEDROCK_TEMPERATURE=0
```

`BEDROCK_MAX_OUTPUT_TOKENS` defaults to 4096 in code; copying `backend/.env.example` sets 1024 for the documented pilot. The provider makes exactly **one SDK attempt**; automatic retries are disabled. Token-limit or incomplete responses fail with a sanitized `502`, never a partial analysis. The configured maximum output tokens can still be lower than what a large analysis needs; no fixed budget guarantees completion.

Credentials come from the standard AWS provider chain (environment, shared profile, or instance role). The application never stores credentials in source. The identity needs `bedrock:InvokeModel` for the selected model and any required resources. Do not use a real candidate's data for a live experiment without explicit approval. Bedrock calls transmit extracted document text or retrieved excerpts to AWS and can incur charges.

To check that the one-attempt provider configuration resolves without making a network call, run from `backend` after setting the variables above:

```powershell
python -c "from app.config import get_settings; from app.providers import BedrockProvider, build_provider; p = build_provider(get_settings()); assert isinstance(p, BedrockProvider) and p.max_attempts == 1, 'One-attempt Bedrock configuration required'; print('Bedrock SDK total attempts:', p.max_attempts)"
```

This constructs no SDK client, resolves no credentials, and calls no AWS endpoint. Stop after a failure rather than resubmitting unless separately authorized. See [docs/rag.md](docs/rag.md) for the live-pilot limits and [docs/evaluation.md](docs/evaluation.md) for the historical results.

---

## Productionization and scalability

Implemented deployment assets:

- `docker-compose.yml` runs FastAPI, PostgreSQL/pgvector, Redis, nginx-served frontend, a one-shot Alembic migration service, and Caddy TLS termination. `docker-compose.local.yml` is a loopback-only development overlay that was built and verified end to end on 2026-12-15.
- `deploy/aws/` contains a CloudFormation/EC2/CloudFront demo stack script set with Systems Manager access, Parameter Store configuration, and CloudWatch logs.
- The API container runs non-root with a read-only root filesystem; health checks and resource limits are defined.
- PostgreSQL stores documents, chunks, embeddings, analyses, and revision counters; Redis provides distributed rate limiting.

Status: the **local Docker Compose stack was verified** on 2026-12-15 (images, health checks, PostgreSQL/pgvector, Redis, migrations, persistence, non-root users, log redaction). The **AWS deployment remains implementation-only**: no deployment, AWS provisioning, load test, cost test, or multi-region run was performed. See [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md).

Known scalability gaps:

- Chat retrieval uses exact pgvector scans; an ANN index is deferred until filtered scans are large.
- Embedding is synchronous with upload and one request per chunk; there is no batching, queue, backfill, or re-embedding job.
- Structured analysis is synchronous and can exceed provider timeouts for large documents.
- There is no autoscaling, job queue, or background worker topology.
- There is no load, soak, or concurrency test at realistic scale.

---

## Observability

Implemented:

- `GET /api/health` (liveness) and `GET /api/ready` (database/Redis readiness).
- Provider logs with request ID, model ID, latency, token counts, and outcome; no prompt or document text.
- Sanitized error envelopes; bearer tokens and JWTs are redacted.
- Embedding operation records with status and retry metadata.

Missing:

- Metrics (latency histograms, error rates, token/cost counters, retrieval quality).
- Distributed tracing across API, database, retrieval, and provider calls.
- Dashboards and alerting.
- Per-user or per-tenant cost attribution.
- A production log aggregation/SIEM integration.

---

## Technical trade-offs and alternatives considered

| Decision | Alternative | Why this choice |
| --- | --- | --- |
| Deterministic Python scoring | Let the model return a score | Auditable, reproducible, and independent of model phrasing; the model still classifies evidence |
| BM25 default, hybrid optional | Vector-only retrieval | Lexical is deterministic and needs no embedding service; hybrid adds recall where configured |
| Exact pgvector scan | ANN index (HNSW/IVFFlat) | Filtered scans are small at pilot scale; ANN can return fewer than `top_k` under selective filters |
| Strict Pydantic schemas + evidence checks | Trust model JSON | Model output is untrusted; invalid output fails closed |
| Synchronous upload/analysis | Queue + background workers | Simpler demo and easier failure semantics; acknowledged scalability limit |
| Mock provider as default | Require Bedrock for every run | Reviewers can run the workflow offline with no credentials or cost |
| Provider protocol boundary | Direct SDK calls in routes | Keeps SDK, prompts, and storage out of routes; enables fakes |
| OIDC/JWT, no custom auth | Session cookies or local users | Standards-based, no password storage, works with Cognito or generic OIDC |
| No LangChain/LangGraph/agents | Framework orchestration | The assignment needs grounded analysis and chat, not autonomous planning; fewer moving parts and clearer evidence |

---

## How AI coding tools were used

This project used AI coding assistance during development and during this cleanup pass. The disclosure is evidence-based and deliberately modest.

### Repository evidence

- `.github/copilot-instructions.md`, `.github/instructions/`, and `.github/skills/` are tracked project rules and reusable prompts for GitHub Copilot. They define review, testing, security, and documentation standards.
- Git history contains commits labelled `Agent host session <id> - baseline checkpoint`, which record an agentic coding host used during development. The specific tool and conversation content are not recorded in the repository; the developer must confirm the tool name if the submission requires it.
- Commit history and documentation record iterative work on ingestion, evaluation, PostgreSQL persistence, hybrid retrieval, and live-pilot verification. These are repository facts, not reconstructions of prompts.

### Representative tasks

Evidence supports AI assistance on:

- scaffolding and iterating the FastAPI/React foundation;
- adding and refining ingestion, chunking, and retrieval;
- adding PostgreSQL persistence and pgvector retrieval;
- writing and repairing tests and documentation;
- reviewing generated code with the repository's `review-ai-generated-code` skill.

Exact prompts, dates, and conversation transcripts were not retained. This log does not invent them.

### Review and verification

- Generated changes were treated as untrusted until tests, Ruff, mypy, and manual review passed.
- The repository's review skill asks for scope, layering, invented APIs, error handling, security, and test-quality checks before accepting generated code.
- The developer remains responsible for architecture, security decisions, public contracts, and final verification. AI suggestions were not accepted merely because they compiled.
- During this pass, broad `# type: ignore` suppression, mocked behavior changes, and fabricated live-AI evidence were rejected. Type errors were fixed at their source, with a narrow mypy override only for third-party packages that ship no type information.
- Documentation claims were checked against code and recorded evidence; historical live results are labelled as historical.

### What this pass did not do

- No live Bedrock call, AWS deployment, or paid service was used.
- No screenshot, test result, user activity, or model output was fabricated.
- No claim of general model accuracy, production readiness, or compliance is made.

**Developer confirmation needed:** confirm the exact AI tools and any usage details required by the assignment brief, and add them to [docs/ai-usage-log.md](docs/ai-usage-log.md) if the brief requires a personal statement.

---

## What I would do differently

**Create a small human-labelled evaluation set earlier.** The project built deterministic fixtures and a bounded three-case live pilot before it had a reviewable set of human judgements. That made it easy to prove score arithmetic but hard to say anything defensible about classification accuracy or evidence relevance. I would label 20–30 synthetic resume/job pairs at the start and treat them as the quality baseline.

**Add CI and quality gates on day one.** The repository had extensive tests but no pull-request workflow until this pass, and mypy accumulated 24 errors that became background noise. A CI gate from the first commit would have made the type baseline visible and prevented documentation from drifting ahead of verification.

**Instrument metrics, tracing, and cost earlier.** Logs record request ID, model, latency, and tokens, but there are no metrics, traces, dashboards, or cost attribution. The live pilot had to reconstruct cost from a ledger. Instrumenting the provider boundary at the start would make latency/cost regressions visible without bespoke scripts.

**Separate offline deterministic tests from live-provider evaluation explicitly.** The project mixed contract tests, hand-assigned retrieval vectors, and historical live runs in the same narrative. The current documentation separates them, but the separation should have existed before the first live experiment so no reader could mistake a contract test for model quality.

**Plan asynchronous embedding and backfill before scaling.** Embedding is synchronous with upload, one request per chunk, with no batch or re-embedding job. That is fine for three synthetic files and wrong for a real corpus. I would design a queue, idempotent backfill, and model-version migration before adding more documents.

**Keep documentation and implementation status synchronized.** The earlier README, `docs/rag.md`, and the M4a specification disagreed about live verification, persistence, and test counts. The fix is not better wording; it is a status table generated or reviewed alongside each milestone, with historical results clearly dated.

This retrospective is based on the repository's recorded engineering history; the developer should confirm and personalize it before submission.

---

## Known limitations and future improvements

- The default mock provider is not AI. It cannot reliably assess skills, gaps, or suitability.
- Live model classification, evidence relevance, recommendation quality, and prompt-injection resistance are not measured. The bounded pilot verified integration, not accuracy.
- Lexical retrieval misses synonyms; the vector gate can admit topically similar but non-supporting passages and can miss paraphrases above the ceiling.
- Citation membership validation does not prove semantic entailment.
- PDF layout and DOCX table reconstruction are best-effort; OCR is not supported.
- Memory mode loses documents and analyses on restart. PostgreSQL mode was verified locally against PostgreSQL 17/pgvector in the integration suite on 2026-12-15 (808 passed, 0 skipped).
- No ANN index, embedding backfill, batch embedding, or asynchronous analysis.
- No hosted OIDC tenant, real-user test, penetration test, or compliance certification.
- No production deployment, load test, or cost/quotas verification in this pass.
- No MCP server/client, multi-agent orchestration, autonomous tool use, or LangChain/LangGraph migration. These are not assignment requirements and are not claimed.

Planned next steps: a human-labelled evaluation set, CI-enforced evaluation thresholds, provider metrics/tracing, asynchronous embedding and backfill, ANN indexing when scans grow, and a verified hosted pilot with an authorized identity provider.

---

## Screenshots and evidence

All screenshots below are from the recorded **T0 local mock-mode** browser journey on 2026-12-08 (baseline `3155a84`). They demonstrate the workflow, error handling, keyboard accessibility, and memory-loss recovery. They **do not** demonstrate live Bedrock output or model quality.

### Key screenshots

| Two jobs retained | Mock analysis | Mock chat |
| --- | --- | --- |
| ![Two jobs retained](docs/evidence/m4a4/screenshots/04-two-jobs-retained.png) | ![Mock analysis](docs/evidence/m4a4/screenshots/05-mock-analysis-first-job.png) | ![Mock chat](docs/evidence/m4a4/screenshots/06-mock-chat-first-job.png) |

### Workflow

| Screenshot | What it shows |
| --- | --- |
| [01-initial-load.png](docs/evidence/m4a4/screenshots/01-initial-load.png) | Empty state and memory-mode explanation |
| [02-resume-uploaded.png](docs/evidence/m4a4/screenshots/02-resume-uploaded.png) | Resume uploaded and selected |
| [03-first-job-uploaded.png](docs/evidence/m4a4/screenshots/03-first-job-uploaded.png) | First job uploaded |
| [04-two-jobs-retained.png](docs/evidence/m4a4/screenshots/04-two-jobs-retained.png) | Both jobs retained and independently selectable; vector indexing shown as not enabled |

### Analysis and evidence

| Screenshot | What it shows |
| --- | --- |
| [05-mock-analysis-first-job.png](docs/evidence/m4a4/screenshots/05-mock-analysis-first-job.png) | `LOCAL MOCK PREVIEW`, literal comparison, no percentage, first job |
| [07-mock-analysis-second-job.png](docs/evidence/m4a4/screenshots/07-mock-analysis-second-job.png) | Same workflow bound to the second job; prior result cleared |

### Grounded chat (mock preview)

| Screenshot | What it shows |
| --- | --- |
| [06-mock-chat-first-job.png](docs/evidence/m4a4/screenshots/06-mock-chat-first-job.png) | Illustrative mock answer, no citation claim, retrieved excerpts disclosure |
| [08-mock-chat-second-job.png](docs/evidence/m4a4/screenshots/08-mock-chat-second-job.png) | Chat bound to the second job |

### Delete, errors, and recovery

| Screenshot | What it shows |
| --- | --- |
| [09-delete-confirmation.png](docs/evidence/m4a4/screenshots/09-delete-confirmation.png) | Accessible confirmation naming the file and consequence |
| [10-delete-cancelled-document-retained.png](docs/evidence/m4a4/screenshots/10-delete-cancelled-document-retained.png) | Cancel keeps the document |
| [11-after-delete-consistent-state.png](docs/evidence/m4a4/screenshots/11-after-delete-consistent-state.png) | Confirmed delete clears affected state |
| [12-forced-error-invalid-pdf.png](docs/evidence/m4a4/screenshots/12-forced-error-invalid-pdf.png) | Actionable 422 error for an invalid PDF |
| [18-before-backend-restart.png](docs/evidence/m4a4/screenshots/18-before-backend-restart.png) | State before stopping the backend |
| [19-backend-stopped-error.png](docs/evidence/m4a4/screenshots/19-backend-stopped-error.png) | Clear "cannot reach the backend" error |
| [20-after-restart-empty-state.png](docs/evidence/m4a4/screenshots/20-after-restart-empty-state.png) | Empty state after restart, with memory-loss explanation |
| [21-recovered-after-restart.png](docs/evidence/m4a4/screenshots/21-recovered-after-restart.png) | Fresh analysis works after recovery |

### Keyboard and accessibility

| Screenshot | What it shows |
| --- | --- |
| [13-keyboard-focus-indicator.png](docs/evidence/m4a4/screenshots/13-keyboard-focus-indicator.png) | Visible focus indicator |
| [14-keyboard-job-selected.png](docs/evidence/m4a4/screenshots/14-keyboard-job-selected.png) | Keyboard selection |
| [15-keyboard-analysis.png](docs/evidence/m4a4/screenshots/15-keyboard-analysis.png) | Keyboard-triggered analysis |
| [16-keyboard-delete-dialog.png](docs/evidence/m4a4/screenshots/16-keyboard-delete-dialog.png) | Focus trapped in the delete dialog |
| [17-keyboard-after-delete.png](docs/evidence/m4a4/screenshots/17-keyboard-after-delete.png) | Focus restored after delete |

Supporting artifacts: [journey-run.log](docs/evidence/m4a4/journey-run.log) (29/29 checks), [api-transcript.txt](docs/evidence/m4a4/api-transcript.txt), [a11y-run.log](docs/evidence/m4a4/a11y-run.log) (25/25 checks), [accessibility-tree.json](docs/evidence/m4a4/accessibility-tree.json). The screen-reader sub-check was not verified; see the M4a evidence record.

### Historical live-provider evidence

- [docs/evidence/rag-pilot-ledger.json](docs/evidence/rag-pilot-ledger.json) — 14 successful requests, 0 failures, estimated US$0.00103, 2026-12-10, synthetic text.
- [docs/evidence/vector-threshold-calibration.json](docs/evidence/vector-threshold-calibration.json) — 20 live Titan requests over a fixed synthetic corpus.
- [docs/evidence/calibration-run.log](docs/evidence/calibration-run.log) — calibration output.

The screenshots in this section are mock-mode evidence. Recorded live-mode evidence dated 2026-12-14 is under [docs/evidence/live-demo](docs/evidence/live-demo/README.md); it was not re-run or re-captured in this pass. The exact safe capture steps remain in [Reviewer demo](#10-no-genuine-ai-mode-screenshot-is-included).

---

## Documentation index

- [docs/rag.md](docs/rag.md) — retrieval, embeddings, hybrid ranking, grounded responses, limitations.
- [docs/evaluation.md](docs/evaluation.md) — offline datasets, metrics, historical live pilot, calibration.
- [docs/embedding-orchestration.md](docs/embedding-orchestration.md) — embedding operations, retries, concurrency.
- [docs/ai-usage-log.md](docs/ai-usage-log.md) — evidence-based AI usage log and items for developer confirmation.
- [docs/m4a-verified-synthetic-demo-path.md](docs/m4a-verified-synthetic-demo-path.md) — historical M4a specification, baseline evidence, and status update.
- [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md) — local Docker runbook, verification results, Bedrock credential options, and AWS ECS/RDS/ElastiCache/S3/CloudFront preparation.
- [docs/QUALITY_BASELINE.md](docs/QUALITY_BASELINE.md) — pre-change baseline commands and results.
- [docs/ENGINEERING_QUALITY_REVIEW.md](docs/ENGINEERING_QUALITY_REVIEW.md) — findings, fixes, and remaining limitations.
- [docs/CI_CD.md](docs/CI_CD.md) — workflow jobs, permissions, local reproduction, and scanner limitations.
- [docs/INTERVIEW_TECHNICAL_WALKTHROUGH.md](docs/INTERVIEW_TECHNICAL_WALKTHROUGH.md) — code-derived architecture and interview talking points.
- [deploy/aws/README.md](deploy/aws/README.md) — existing EC2/CloudFront demo deployment assets and operational notes.
- [backend/tests](backend/tests) — offline and integration test suites and fixtures.
- [frontend/test](frontend/test) — frontend configuration, auth, and API client tests.

---

## Assignment mapping

| Assignment expectation | Where it is demonstrated |
| --- | --- |
| Working full-stack AI application | FastAPI + React workflow; mock and Bedrock provider paths |
| Genuine RAG, not a single prompt | Scoped BM25 + optional pgvector hybrid retrieval; grounded chat |
| Structured LLM output and validation | Strict Pydantic schemas, evidence references, rejection paths |
| Evidence and citations | Chunk-level evidence, source-scope and anchor checks, citation badges |
| Deterministic scoring | Python-weighted alignment score, independent of model score generation |
| Abstention | Insufficient-evidence flags and no-generation abstention path |
| Authentication and data isolation | OIDC/JWT verification, owner-scoped routes and SQL |
| Security controls | Upload limits, rate limits, CORS, headers, production fail-closed config |
| Tests and evaluation | 742 offline backend tests, 808 with integration services, 36 frontend tests, deterministic evaluation scripts |
| Documentation and screenshots | This README, linked evidence gallery, historical live-pilot ledger |
| AI-assisted development disclosure | [How AI coding tools were used](#how-ai-coding-tools-were-used) and [docs/ai-usage-log.md](docs/ai-usage-log.md) |
| Retrospective | [What I would do differently](#what-i-would-do-differently) |

Not claimed: agentic tool use, MCP, production readiness, general model accuracy, customer delivery, or compliance. The recorded live run validates integration on synthetic text, not model quality.
