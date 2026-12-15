# M4a: Verified synthetic demo path

> **Historical specification and evidence record.** This document was written against commit `3155a84` on 2026-12-07. Its baseline measurements and "not run" labels describe that baseline, not the current repository. Current status and current commands live in [README.md](../README.md), [rag.md](rag.md), and [evaluation.md](evaluation.md).
>
> Post-baseline changes that supersede individual baseline statements (status
> checked 2026-12-15; see [README.md](../README.md) for canonical current details):
>
> | Topic | Baseline in this document | Later state |
> | --- | --- | --- |
> | Repository HEAD | `3155a84` (2026-12-07) | `3295fa4` (2026-12-15) plus cleanup working-tree changes |
> | Backend tests | 584 passed, 50 skipped | 742 passed, 66 skipped offline; 808 passed with PostgreSQL/pgvector and Redis (2026-12-15) |
> | mypy | 24 errors in 5 files | 0 errors; narrow third-party import overrides in `backend/pyproject.toml` |
> | Frontend tests | 5 passed | 39 passed (2026-12-15) |
> | Analysis/revision persistence | process-local at baseline | durable in PostgreSQL mode (`002_analysis_state`) |
> | Live Bedrock/Titan | optional, not run | bounded synthetic pilots recorded 2026-12-10 and 2026-12-14; historical evidence, not re-run |
> | Tracked review patch | present and untouched | removed as an unused review artifact |
>
> The M4a evidence appendices remain valid for the T0 mock-mode browser run they describe. They do not establish live AI behavior.

Status: **Specification for owner review (M4a.1)**. This document defines the work; it does not implement it.

| Item | Value |
| --- | --- |
| Specification date | 2026-12-07 |
| Repository | `SkillBridge` |
| Branch | `main` |
| Baseline commit | `3155a844020c9c53a96ec45b8ba67add60eaac85` |
| Baseline working tree | Clean before this document was created |
| Scope | Specification and verification evidence only |
| Application changes in M4a.1 | None |
| Commit or push in M4a.1 | None |

Evidence labels used in this document:

| Label | Meaning |
| --- | --- |
| `[Verified: code]` | Confirmed by reading the named source file at the baseline commit. |
| `[Verified: run]` | Confirmed by executing the named command at the baseline commit. |
| `[Proposed]` | A design decision for M4a that is not yet implemented. |
| `[Assumption]` | Believed true but not proven by code or a run. Must be checked before use. |
| `[Open decision]` | Needs owner or reviewer approval before the dependent phase starts. |

Requirement and acceptance-criteria IDs are stable. Do not renumber them after review; add new IDs instead.

---

## A. Purpose, scope, and decisions

### A.1 Purpose

M4a proves that the existing SkillBridge capabilities work together as one reproducible local demo on synthetic documents. The demonstration must show upload, document selection, analysis, grounded chat, and deletion without presenting mock behaviour as real AI quality.

M4a is a verification and journey-completion milestone, not a product rewrite. It closes only the verified frontend and evidence gaps that prevent a reviewer from running and judging the demo. Existing retrieval, persistence, provider, and scoring designs remain authoritative.

### A.2 Owner-approved defaults

These defaults were approved before this specification and are not open for re-litigation inside M4a.

| Decision | Approved default |
| --- | --- |
| Demo location | Local machine only |
| Required provider | Local mock provider |
| Bedrock | Optional; separately approved for any live call |
| Identity | Local single-user development identity only |
| Review patch cleanup | Excluded |
| Production deployment | Excluded |
| Multi-user authentication | Excluded |
| Security certification | Excluded |
| Live AWS requirement | Excluded from M4a completion |
| New infrastructure | Excluded |
| Rewrite or framework migration | Excluded |
| Vector database | Excluded; existing pgvector path only |
| Orchestration framework | Excluded |
| External embedding provider | Excluded for the synthetic demo |

These approved defaults are separate from owner decisions M4A-OD-001 through M4A-OD-009 (OD-001 through OD-009) in J.2. OD-001 through OD-009 were accepted by the owner on 2026-12-07 (see J.2); implementation authorization remains not granted.

### A.3 In scope

- A verified baseline record: commit, tools, commands, results, and pre-existing failures.
- One canonical synthetic journey using `demo-data/sample-resume.txt`, `demo-data/sample-job.txt`, and `demo-data/sample-job-2.txt` as UTF-8 TXT.
- The backend already accepts PDF, DOCX, and UTF-8 TXT; the required T0 canonical demo uses UTF-8 TXT only. PDF and DOCX remain optional verification and are not required for M4a completion.
- An API contract matrix grounded in `backend/app/main.py` and `backend/app/models.py`.
- A frontend journey audit grounded in `frontend/src/api.ts` and `frontend/src/main.tsx`.
- Honest separation of mock, PostgreSQL-backed, and optional live-Bedrock evidence.
- Traceable requirements, acceptance criteria, risks, open decisions, and phased execution.
- A final evidence and readiness review phase.

### A.4 Out of scope

M4a.1 does not implement later phases. A later phase may change the files named in section I only after its review gate approves that work.

- Implementing any M4a phase in this document's change.
- Changing application source, tests, fixtures, API contracts, database schema, dependencies, configuration, or ADRs.
- Adding browser-automation infrastructure or new frontend test dependencies without separate approval.
- Running migrations, live Bedrock, live Titan embeddings, or any external paid call.
- Claiming model accuracy, retrieval quality, production readiness, or security certification.
- Committing, pushing, merging, rebasing, resetting, amending, cherry-picking, or deleting branches.
- Modifying `skillbridge-rag-review.patch`.
- Changing environment variables or credentials.

### A.5 Authoritative sources

This specification summarises and links; it does not replace these sources.

| Topic | Authoritative source |
| --- | --- |
| Setup, commands, limitations | [README.md](../README.md) |
| Retrieval, hybrid ranking, grounded chat | [rag.md](rag.md) |
| Offline evaluation and live-pilot limits | [evaluation.md](evaluation.md) |
| Embedding orchestration, retries, concurrency | [embedding-orchestration.md](embedding-orchestration.md) |
| API routes and error mapping | [backend/app/main.py](../backend/app/main.py) |
| Pydantic contracts | [backend/app/models.py](../backend/app/models.py) |
| Settings and validation | [backend/app/config.py](../backend/app/config.py) |
| Frontend request and response validation | [frontend/src/api.ts](../frontend/src/api.ts) |
| Frontend journey and state handling | [frontend/src/main.tsx](../frontend/src/main.tsx) |
| Backend API tests | [backend/tests/test_api.py](../backend/tests/test_api.py) |
| PostgreSQL integration tests | [backend/tests/test_postgres_integration.py](../backend/tests/test_postgres_integration.py) |
| PostgreSQL retrieval tests | [backend/tests/test_postgres_retrieval.py](../backend/tests/test_postgres_retrieval.py) |

No ADR directory was found in the verified tree. No ADR was created or changed.

---

## B. Verified baseline

### B.1 Repository state

`[Verified: run]` on 2026-12-07:

```text
git rev-parse HEAD        -> 3155a844020c9c53a96ec45b8ba67add60eaac85
git branch --show-current -> main
git status --short        -> (no output)
git diff --check          -> exit 0
```

The baseline working tree was clean. `feature/skillbridge-current-work` points at the same commit. Other observed branches are `feature/bedrock-titan-embeddings` and `feature/postgres-persistence-compatibility`; M4a does not merge or compare them.

### B.2 Tool versions observed

| Tool | Observed version |
| --- | --- |
| Python | 3.13.3 |
| Node.js | v22.12.0 |
| npm | 10.9.0 |

Backend dependencies are pinned in [backend/requirements.txt](../backend/requirements.txt). Frontend dependencies are declared in [frontend/package.json](../frontend/package.json). M4a must not change either file.

### B.3 Commands and results

| Command | Working directory | Result | Evidence label |
| --- | --- | --- | --- |
| `python -m pytest -q` | `backend` | **584 passed, 50 skipped** in 9.33 s; exit 0 | `[Verified: run]` |
| `python -m ruff check .` | `backend` | **All checks passed!**; exit 0 | `[Verified: run]` |
| `python -m mypy app` | `backend` | **24 errors in 5 files**; exit 1 | `[Verified: run]` |
| `npm.cmd test` | `frontend` | **5 passed, 0 failed**; exit 0 | `[Verified: run]` |
| `npm.cmd run build` | `frontend` | Type-check and Vite build succeeded; exit 0 | `[Verified: run]` |
| `npx.cmd tsc --noEmit -p tsconfig.json` | `frontend` | No output; exit 0 | `[Verified: run]` |
| `python -m scripts.evaluate_benchmark` | `backend` | Deterministic mode, **PASS**, 18/18 score-arithmetic cases | `[Verified: run]` |
| `python -m scripts.evaluate_retrieval` | `backend` | 12 cases, 7 scored; offline hand-assigned vectors | `[Verified: run]` |
| `python -m scripts.evaluate_chat` | `backend` | **5/5** structured-chat contract cases | `[Verified: run]` |

The 50 skipped backend tests are the opt-in PostgreSQL integration tests. No PostgreSQL integration test was executed for this baseline. That is a deliberate, recorded gap, not a passing result.

The mypy result is a pre-existing baseline condition. M4a must not describe the backend as type-check clean. The target is no new mypy errors in touched code; making the existing 24 errors disappear is outside M4a.

### B.4 Offline evaluation facts

- The benchmark result is score arithmetic only. `classification_accuracy` is `null`. Evidence quality and recommendation quality are explicitly `NOT MEASURED` because they require real model output and independent human review.
- The retrieval result uses hand-assigned vectors to test fusion behaviour. It does not measure live Titan embedding quality.
- The retrieval run reported lexical recall@3 `0.7143`, vector recall@3 `1.0`, hybrid recall@3 `0.7143`, source-attribution correctness `1.0`, zero forbidden chunks, zero duplicate chunks, and an unsupported-query evidence exposure rate of `0.2`. These are offline retrieval proxies, not model answer accuracy.
- The chat result tests schema validation, source-ID membership, abstention, and prompt framing against fixed outputs. It does not prove live model quality.
- No live Bedrock request was made for this baseline.
- At the baseline, [rag.md](rag.md) recorded live Titan embeddings and live grounded chat as **not run** because the AWS session had expired. A later bounded synthetic run on 2026-12-10 is recorded in the current `rag.md` and evidence ledger.

### B.5 API smoke observation

`[Verified: run]` An ad hoc in-process FastAPI `TestClient` probe was run against the baseline with the default memory store and mock provider. It uploaded the three synthetic files, listed documents, analysed the first job, asked two chat questions, and deleted the second job.

Observed results:

| Observation | Value |
| --- | --- |
| Uploaded documents | 3 |
| Resume chunks | 7 |
| First job chunks | 6 |
| Upload indexing status | `not_requested`, expected chunks set, zero indexed, not retryable |
| Mock analysis HTTP status | 200 |
| Mock analysis `mode` | `mock` |
| Mock analysis `alignment_score` | `null` |
| Mock analysis requirement count | 24 |
| Mock chat HTTP status | 200 |
| Mock chat evidence count | 4 |
| Mock chat `cited_chunk_ids` | `[]` |
| Mock chat `retrieval` | `null` |
| Second chat, unsupported question | HTTP 200 with a mock preview, not a real answer |
| Delete | HTTP 204; list count decreased |

This probe used an in-memory store and a loopback test transport. It is not browser evidence and does not prove the frontend journey. It does confirm the API-level shape that the canonical journey depends on. The probe was ad hoc, not a committed test; M4a.2 must capture an equivalent reproducible journey test or transcript.

### B.6 Pre-existing conditions that M4a must respect

1. `mypy` is not green at baseline.
2. The frontend has no component or browser test harness. `npm test` checks only the Vite loopback configuration.
3. `GET /api/documents` returns full documents including chunks; the frontend deliberately maps them to `{id, filename, document_type}` and discards the rest.
4. When a document of the same type is selected, the frontend sends `replaces_document_id` for it on the next upload. The backend validates that ID and invalidates analyses for it, but does **not** delete or supersede the earlier document. See D.5.
5. At the baseline, memory-mode documents and chunks lived in backend process memory, and analyses and version counters were process-local; a backend restart lost them. PostgreSQL analysis/revision persistence was added after this baseline.
6. Hybrid runtime mode requires PostgreSQL and `EMBEDDING_LIVE_EXECUTION_ENABLED=true`. Offline and PostgreSQL tests use fake embedding providers; the application path therefore implies live Titan calls.
7. At the baseline the repository contained `skillbridge-rag-review.patch`. It was later removed as an unused review artifact after confirming that no supported code, test, or workflow referenced it.

---

## C. Canonical synthetic demo journey

### C.1 Preconditions

- Baseline commit checked out.
- Backend dependencies installed in `.venv`.
- Frontend dependencies installed.
- Synthetic files exist:
  - [demo-data/sample-resume.txt](../demo-data/sample-resume.txt)
  - [demo-data/sample-job.txt](../demo-data/sample-job.txt)
  - [demo-data/sample-job-2.txt](../demo-data/sample-job-2.txt)
- The required T0 canonical demo uses only those three UTF-8 TXT files. PDF and DOCX extraction exist in the backend but are optional verification under M4A-FR-002A, not required T0 evidence.
- No real candidate data is used.
- Required tier uses `DOCUMENT_STORE=memory`, `RETRIEVAL_MODE=lexical`, and `LLM_PROVIDER=mock`.

### C.2 Start command summary

Windows PowerShell, from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
$env:LLM_PROVIDER = "mock"
$env:ENVIRONMENT = "development"
$env:CORS_ORIGINS = "http://127.0.0.1:5173"
Set-Location backend
python -m app.dev_server --reload
```

In a second PowerShell window:

```powershell
Set-Location frontend
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --port 5173 --strictPort
```

POSIX shells, from the repository root:

```bash
source .venv/bin/activate
export LLM_PROVIDER=mock
export ENVIRONMENT=development
export CORS_ORIGINS=http://127.0.0.1:5173
cd backend
python -m app.dev_server --reload
```

In a second terminal:

```bash
cd frontend
export VITE_API_BASE_URL=http://127.0.0.1:8000
npm run dev -- --port 5173 --strictPort
```

The backend launcher binds `127.0.0.1:8000` with proxy headers disabled. Vite binds `127.0.0.1` and rejects host overrides. `[Verified: code]`

### C.3 Canonical steps

| Step | User action | Expected API behaviour | Expected UI behaviour | Mode boundary |
| --- | --- | --- | --- | --- |
| 1 | Open `http://127.0.0.1:5173` | — | Page loads; document lists are empty; no false error | Local demo |
| 2 | Check backend readiness | `GET /api/ready` returns 200 `{"status":"ready"}` | Not shown directly | Memory store |
| 3 | Upload `sample-resume.txt` as resume | `POST /api/documents/resume` returns 200; type `resume`; chunks > 0; `indexing.status = not_requested` | Resume appears and is selected; result area empty | Mock, memory |
| 4 | Upload `sample-job.txt` as a job | `POST /api/documents/jobs` returns 200; type `job`; chunks > 0 | Job appears and is selected | Mock, memory |
| 5 | Upload `sample-job-2.txt` as a second job | `POST /api/documents/jobs` returns 200; both jobs remain in the list | Both jobs are selectable; the new job is selected | Mock, memory |
| 6 | Select resume and `sample-job.txt`; click **Analyze selected job** | `POST /api/analysis/{job_id}?resume_id=...` returns 200; `mode = mock`; `alignment_score = null`; requirements > 0 | `LOCAL MOCK PREVIEW`; literal text comparison; no percentage; states the output is synthetic and deterministic, not genuine AI assessment or a hiring prediction | Mock |
| 7 | Ask a question on that pair | `POST /api/chat` returns 200; mock preview text; evidence may be non-empty; `retrieval = null`; `cited_chunk_ids = []` | Answer labelled as an illustrative synthetic preview, not an AI answer; evidence listed as retrieved excerpts, not as proof | Mock |
| 8 | Select `sample-job-2.txt` | No analysis call yet | Previous result and answer clear; chat is disabled until analysis | Client state |
| 9 | Analyze the second job | Analysis returns 200 for the second `job_id`; result reflects the second job's requirements | The displayed job name and result match the second job | Mock |
| 10 | Ask a question on the second pair | Chat returns 200 bound to the second analysis | Answer names the second job | Mock |
| 11 | Resubmit a chat request with a stale analysis through the API or a deliberately stale client state | `POST /api/chat` returns 409 with reanalysis guidance | UI shows an actionable reanalysis message, not a generic failure | Contract |
| 12 | Delete the second job | `DELETE /api/documents/{id}` returns 204 | Confirmation is shown first; after deletion the list updates and selections/results clear | Contract |
| 13 | Stop and restart the backend, then reload the browser | `GET /api/documents` returns an empty list in memory mode | Page shows an empty state that explains memory-mode loss and does not display stale documents, analyses, or chat; see C.5 | Documented limitation |

Step 11 is normally prevented by the frontend's client-side analysis/selection guard. It still must be verified at the API level and handled by the UI if the guard is bypassed or a document changes elsewhere.

### C.4 Journey invariants

- One resume can be analysed against multiple jobs.
- Selecting a different resume or job clears the previous result and chat.
- Chat never switches jobs implicitly. If the question names another uploaded job, the API returns a refusal message with no evidence. `[Verified: code]`
- Mock analysis never shows a numeric score. Its output is synthetic and deterministic; it is not genuine AI assessment, a hiring prediction, or an employability guarantee.
- Mock chat never presents the preview as an AI answer.
- A deleted or replaced document invalidates affected analyses.
- The demo must not require PostgreSQL, AWS, credentials, or network access in the required tier.

### C.5 Backend restart and browser recovery test (M4A-AC-017)

This test is required in T0. It verifies that the UI recovers truthfully after a backend restart and does not imply that memory-mode data survives.

1. Start the required T0 configuration from C.2.
2. Upload the three synthetic documents and perform the supported journey, including one analysis and one chat response.
3. Stop the backend process.
4. Restart the backend with the same T0 configuration.
5. Reload the browser page.
6. Verify that the document list is empty and that no stale document, analysis, or chat state is displayed as though it still exists.
7. Verify that the UI clearly states that in-memory documents and process-local analyses were lost after the restart.
8. Perform a subsequent action, such as uploading a synthetic file again. It must either work normally or fail with a clear, recoverable error and a next action.

Record the commands, browser, timestamp, before/after screenshots or recording, and the API response after reload. Do not record this test as PostgreSQL persistence evidence; T1 is the only optional tier that may claim documents survive a backend restart.

---

## D. Verified API contract matrix

### D.1 Identity and error envelope

All document, indexing, analysis, chat, and delete routes depend on `get_current_owner_id`. `[Verified: code]`

| Condition | Status | Detail |
| --- | --- | --- |
| `ENVIRONMENT` is not `development` | 503 | `Authenticated identity is not configured.` |
| Peer is not loopback, or a known forwarding header is present | 403 | `Development identity requires a direct loopback connection.` |
| Blank identity header | 400 or 422 | Header validation may return 422 before the blank check |
| Missing or unreadable document | 404 | Route-specific detail |
| Storage failure | 503 | `Document storage is unavailable.` |
| Retrieval failure | 503 | `Retrieval is unavailable.` |

`X-Development-User` defaults to `development-user`. It is spoofable and is **not authentication**.

Application errors use FastAPI's envelope `{"detail": "..."}`. Request-validation errors can use FastAPI's structured 422 list instead of a string. The frontend must not assume every non-2xx body has the same shape.

### D.2 Endpoint matrix

| ID | Method and path | Request | Success | Main errors | Verified notes |
| --- | --- | --- | --- | --- | --- |
| API-01 | `GET /api/health` | None | 200 `{status, environment}` | — | No owner dependency. |
| API-02 | `GET /api/ready` | None | 200 `{status: "ready", environment}` | 503 storage unavailable | Calls catalog readiness. |
| API-03 | `POST /api/documents/resume` | Multipart `file`; optional form `replaces_document_id` | 200 `DocumentUploadResponse` | 404 replacement; 415 extension; 413 size; 422 empty/unreadable/validation; 503 storage | Resume type enforced. |
| API-04 | `POST /api/documents/jobs` | Multipart `file`; optional form `replaces_document_id` | 200 `DocumentUploadResponse` | Same as API-03 | Job type enforced. |
| API-05 | `GET /api/documents/{id}/indexing` | Path id | 200 `IndexingStatus` | 404; 503 | With no indexer returns `not_requested`. |
| API-06 | `POST /api/documents/{id}/indexing/retry` | Path id | 200 `IndexingStatus` | 404; 409 not enabled or in progress; 503 | Embedding failure is logged, but the route usually returns a status object. |
| API-07 | `GET /api/documents` | None | 200 `list[Document]` | 503 | Includes chunks; `owner_id` excluded. |
| API-08 | `DELETE /api/documents/{id}` | Path id | 204, no body | 404; 503 | Invalidates analyses and version state. |
| API-09 | `POST /api/analysis/{job_id}?resume_id=...` | No body | 200 `AnalysisResponse` | 404 wrong/missing/type; 409 changed; 502 provider or invalid output; 503 storage | Runs synchronously. |
| API-10 | `POST /api/chat` | JSON `ChatRequest` | 200 `ChatResponse` | 404; 409 stale/mismatched; 422 validation; 502 provider; 503 retrieval | Also returns 200 refusal for an explicit other-job request. |

### D.3 Document and indexing contracts

`DocumentUploadResponse` extends `Document`. `owner_id` is excluded from serialisation. `[Verified: code]`

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | UUID generated on upload. |
| `filename` | string | Basename of the uploaded name. |
| `document_type` | `resume` or `job` | Fixed by the route. |
| `content_type` | string | Upload content type or `application/octet-stream`. |
| `created_at` | ISO datetime | UTC. |
| `chunks` | `Chunk[]` | Full provenance-bearing chunks. |
| `indexing` | `IndexingStatus` | Upload only. |

`IndexingStatus`:

| Field | Type | Meaning |
| --- | --- | --- |
| `status` | `not_requested`, `pending`, `indexed`, `partial`, `failed` | Current state for the document version. |
| `expected_chunks` | integer | Chunk count for the version. |
| `indexed_chunks` | integer | Successfully embedded chunks. |
| `retryable` | boolean | Whether a retry can make progress. |

In memory or lexical mode the indexer is absent, so upload and status return `not_requested` with `retryable = false`. Retry returns 409 `Embedding indexing is not enabled.` `[Verified: code]`

### D.4 Analysis contract

`AnalysisResponse`:

| Field | Type | Notes |
| --- | --- | --- |
| `resume_id` | string | Echoed selection. |
| `job_id` | string | Echoed selection. |
| `generation_id` | string or null | Assigned after generation and stored for chat matching. |
| `alignment_score` | number or null | Must be null exactly when `mode = mock`; 0–100 when `mode = ai`. |
| `requirements` | array | At least one scored requirement. |
| `resume_recommendations` | string array | Empty in mock. |
| `skills_to_develop` | array | Empty in mock. |
| `mode` | `ai` or `mock` | Explicit evidence boundary. |

Each scored requirement includes `skill`, `normalized_skill`, `importance`, `weight`, `description`, `classification`, `evidence`, `explanation`, and optional `evidence_source` with document id, filename, page, section, section type, and chunk id.

The mock analyser splits job lines, looks for literal shared words in resume chunks, and labels a line `partial` when any shared word exists. It is not requirement extraction or skill assessment. `[Verified: code]` In required T0, `mode = mock` always has `alignment_score = null`. In optional T3, `mode = ai` may return a score from 0 to 100; the API describes it as a resume-job alignment percentage, not a hiring probability or employability guarantee.

### D.5 Chat contract and verified quirks

`ChatRequest` requires `resume_id`, `job_id`, a non-empty question of at most 2,000 characters, and the complete `AnalysisResponse`. The server compares the submitted analysis with the latest stored analysis for the owner and pair. A mismatch is 409. `[Verified: code]`

`ChatResponse`:

| Field | Type | Notes |
| --- | --- | --- |
| `answer` | string | Mock preview, abstention, refusal, or AI answer. |
| `evidence` | `Evidence[]` | Retrieved chunks with source metadata and quote. |
| `retrieval` | `RetrievalSummary` or null | Present only for hybrid retrieval. |
| `cited_chunk_ids` | string array | Citations accepted from structured AI output; empty in mock. |

Verified quirks:

1. `replaces_document_id` does not delete, rename, or supersede the earlier document. It only requires that an owned document of the same type exists and invalidates analyses for that document. Both the old and new documents remain listed. `[Verified: code]`
2. The frontend automatically sends `replaces_document_id` for the selected document of the same type. This preserves both jobs in the list but invalidates analyses for the previously selected job. The canonical journey is still valid because the UI clears and reanalyzes after selection. `[Verified: code]`
3. If another job exists and the question names it or asks for another job, the API returns 200 with a message telling the user to select and analyse that job. It does not switch implicitly. `[Verified: code]`
4. In mock mode the chat route uses `preview_answer` and does not call the provider. Evidence may still be retrieved and returned, but `cited_chunk_ids` stays empty. `[Verified: code]`
5. In lexical mode `retrieval` is null. The frontend currently discards both `retrieval` and `cited_chunk_ids`. `[Verified: code]`
6. `GET /api/documents` returns full chunks. The frontend maps the response to three fields and discards `chunks`, `indexing`, `created_at`, and `content_type`. `[Verified: code]`

### D.6 Contract assumptions to confirm in M4a.2

These are `[Assumption]` items, not verified claims:

- No additional endpoint is needed for the canonical journey.
- The `replaces_document_id` behaviour is intentional enough to keep for M4a, or the frontend will stop sending it automatically. This is OD-002.
- PostgreSQL integration can be run in the target environment with the documented disposable container and opt-in variables.
- The current error details are sufficient for actionable UI messages without backend text changes.

---

## E. Frontend journey and gap audit

### E.1 Current structure

`[Verified: code]` The frontend is one React component in `frontend/src/main.tsx` plus request helpers in `frontend/src/api.ts`. There is no router, state library, component test, or browser test. `npm test` checks only the Vite loopback configuration.

Current state:

- `documents`: mapped list of `{id, filename, document_type}`.
- `resumeId`, `jobId`: selected document IDs.
- `pending`: one global action lock label.
- `error`: one global error string.
- `result`: latest analysis.
- `question`, `chat`: chat form and response.
- `locked`: guard against concurrent actions.

### E.2 Step-by-step audit

| Journey capability | Current behaviour | Verified gap | Requirement |
| --- | --- | --- | --- |
| Upload resume/jobs | Sends multipart file; selects the new document; appends to list | Always sends `replaces_document_id` for the selected same-type document, which invalidates its analysis; no explicit add/replace choice | M4A-FR-002, M4A-FR-004 |
| Document list | Shows filenames and delete buttons | No empty-state guidance; no metadata; list reload loses selection and results | M4A-FR-003, M4A-FR-013 |
| Multi-job retention | Both jobs remain after upload | Not explained; hidden analysis invalidation | M4A-FR-004 |
| Indexing status | Not requested or displayed | API response field discarded; no UI, types, polling, or retry; required T0 and optional T2 state coverage must stay distinct | M4A-FR-005, M4A-FR-005A, M4A-FR-006 |
| Analysis | Runs for selected pair; groups requirements | Good mock labeling and score suppression; optional AI behaviour must stay separately approved | M4A-FR-007, M4A-FR-007A, M4A-FR-008 |
| Evidence display | Shows requirement evidence and source in AI mode | Source uses `evidence_source`; mock explicitly labels shared words | M4A-FR-008 |
| Chat request | Requires current analysis and matching selection | Client guard is good; server remains authoritative | M4A-FR-010 |
| Chat response | Shows answer and all retrieved excerpts | Drops `retrieval` and `cited_chunk_ids`; cannot distinguish cited from merely retrieved; no relevance status | M4A-FR-011 |
| Delete | Deletes immediately, then clears affected selections/results | No confirmation; destructive action is one click | M4A-FR-012 |
| Errors | Maps upload 415/413/422, analysis/chat 502/404/409, and 503 | Delete and indexing use generic messages; 403 identity case not explained; no retry guidance for 503 | M4A-FR-013 |
| Loading | Global lock and text status; disables inputs | No per-card indication; long synchronous analysis has no progress detail | M4A-NFR-005 |
| Empty states | Group-level empty text; initial list error | No document-level onboarding state | M4A-FR-013 |
| Mode disclosure | Header notice, mock result label, mock chat label | Must be preserved and extended to citations/indexing | M4A-FR-014 |
| Accessibility | Labels, `role="status"`, `role="alert"`, `aria-live`, disabled states, delete `aria-label` | No confirmation dialog; focus management after delete/analysis is unspecified | M4A-NFR-004 |

### E.3 Required frontend changes for M4a.3

`[Proposed]`

1. Extend `DocumentReference` or add a separate detail type to carry `indexing`, `content_type`, and `created_at` as needed. Keep response validation strict.
2. Required T0: show `not_requested` per document as `Vector indexing not enabled`, not as failed or pending. Never offer retry when the API reports `retryable = false`.
3. Optional T2 only: when the actual hybrid API returns `pending`, `indexed`, `partial`, or `failed`, show that state with expected/indexed counts and offer retry only when `retryable` is true. Handle retry 409 as an in-progress or not-enabled state, not a crash. Do not fabricate these states from frontend fixtures.
4. Add a delete confirmation that names the file and explains that it removes the document and invalidates its analysis.
5. Preserve `retrieval` and `cited_chunk_ids` in `ChatResponse`; show cited excerpts distinctly from other retrieved excerpts; show relevance status when present; never fabricate these fields in lexical mode.
6. Add document-level empty, loading, and error states with actionable next steps.
7. Remove or make explicit the automatic `replaces_document_id` behaviour so uploading a second job does not silently invalidate the first job's analysis. Preferred: do not send it for an "add another job" action; offer replacement only as an explicit action.
8. Keep the local-only header, identity header, mock labels, and no-hiring-decision copy.

### E.4 What must not change without separate approval

- Vite loopback binding and host-override rejection.
- The fixed development identity header and its local-only warning.
- API base URL default and CORS expectations.
- The single-resume/multi-job model.
- The existing visual language and plain-language limitation copy.
- No router, state library, component library, or browser-test framework added in M4a.

---

## F. Execution modes and evidence boundaries

M4a uses tiers so no one confuses a mock run with model quality.

| Tier | Store | Retrieval | Provider | Network or AWS | M4a status | What it can prove |
| --- | --- | --- | --- | --- | --- | --- |
| T0 | Memory | Lexical | Mock | None | **Required** | The local journey, contracts, UI states, mock labeling, and deletion work. |
| T1 | PostgreSQL | Lexical | Mock | Local DB only | Optional; recorded if run | Documents and chunks persist across backend restart; lexical retrieval still works. |
| T2 | PostgreSQL | Hybrid | Mock chat, live Titan embeddings | AWS Bedrock embeddings | Optional; separately approved; not required | Indexing status, retry, hybrid metadata, and citation surfacing work with real embeddings. |
| T3 | PostgreSQL | Hybrid | Bedrock analysis/chat plus Titan embeddings | AWS Bedrock | Optional; separately approved; not required | Live model output and live grounded chat behaviour. |

Important consequences:

- T0 is the only tier required for M4a completion.
- T1 is offline with respect to AWS but needs a local PostgreSQL/pgvector instance and migrations. It must be recorded as PostgreSQL-backed, not as live AI.
- T2 and T3 are **not** offline. Hybrid runtime mode requires `EMBEDDING_LIVE_EXECUTION_ENABLED=true`, and chat embeds the question through Titan. T3 additionally sends analysis and chat prompts to Bedrock.
- The offline retrieval and chat evaluation scripts use fixed outputs or hand-assigned vectors. They do not upgrade T0 evidence to T2 or T3.
- A mock result must never be described as AI analysis, model quality, or a hiring recommendation.
- A T0 screenshot or log must not be used to imply that Bedrock or embeddings were exercised.

### F.1 What each tier may claim

| Claim | T0 | T1 | T2 | T3 |
| --- | --- | --- | --- | --- |
| Journey works locally | Yes | Yes | Yes | Yes |
| Documents survive backend restart | No | Yes | Yes | Yes |
| Indexing status and retry UI work | `not_requested` only | `not_requested` only | Yes | Yes |
| Hybrid retrieval metadata is surfaced | No | No | Yes | Yes |
| Live Titan embeddings work | No | No | Yes, if approved and successful | Yes, if approved and successful |
| AI alignment score is described as a non-hiring percentage | No | No | No | Yes, if approved and run |
| Live Bedrock analysis/chat quality | No | No | No | Only for the recorded synthetic cases |
| Production readiness | No | No | No | No |

### F.2 Environment matrix

| Variable | T0 | T1 | T2 | T3 |
| --- | --- | --- | --- | --- |
| `ENVIRONMENT` | `development` | `development` | `development` | `development` |
| `LLM_PROVIDER` | `mock` | `mock` | `mock` | `bedrock` |
| `DOCUMENT_STORE` | `memory` | `postgres` | `postgres` | `postgres` |
| `RETRIEVAL_MODE` | `lexical` | `lexical` | `hybrid` | `hybrid` |
| `EMBEDDING_LIVE_EXECUTION_ENABLED` | `false` | `false` | `true` | `true` |
| `DATABASE_URL` | unset | required | required | required |
| AWS credentials | not used | not used | required | required |

T2 and T3 require separate approval before any live call. M4a must not enable them by default.

---

## G. Requirements

### G.1 Functional requirements

| ID | Requirement | Phase | Verification |
| --- | --- | --- | --- |
| M4A-FR-001 | The demo must start both servers on loopback only, with the backend rejecting host and proxy-header overrides and Vite rejecting non-loopback hosts. | M4a.2, M4a.3 | Start commands; `/api/ready`; Vite config test |
| M4A-FR-002 | Required T0: a user must be able to upload one synthetic resume and at least two synthetic job descriptions as UTF-8 TXT, with each job retained and selectable. This is the only format scope required for M4a completion. | M4a.2, M4a.3 | API test plus browser walkthrough |
| M4A-FR-002A | Optional format verification split from M4A-FR-002: the existing PDF and DOCX extraction path may be verified separately with format-specific synthetic files. This is not required for M4a completion, and support must not be claimed from multipart acceptance alone. | Optional; M4a.2 | Format-specific API extraction evidence |
| M4A-FR-003 | The document list must show each document's type and filename, support selection, and provide a clear empty state. | M4a.3 | Browser walkthrough; build |
| M4A-FR-004 | Uploading a new job must not silently invalidate an unrelated job's analysis. Any replacement behaviour must be explicit. | M4a.2, M4a.3 | API journey test; state assertions |
| M4A-FR-005 | Required T0: the UI must display `not_requested` for uploaded documents as `Vector indexing not enabled` or equivalent truthful wording. It must not present `not_requested` as failed or pending, and must not offer retry when the API reports `retryable = false`. | M4a.3 | T0 browser walkthrough; API response |
| M4A-FR-005A | Optional T2 coverage split from M4A-FR-005: with the approved PostgreSQL/hybrid configuration, the UI must present `pending`, `indexed`, `partial`, and `failed` from actual API responses with expected/indexed counts. State coverage must not be fabricated from frontend fixtures presented as end-to-end evidence. A state that cannot be produced is recorded as not verified, not as passed. | Optional; M4a.4 | T2 evidence |
| M4A-FR-006 | Required T0: the UI must not offer retry when `retryable = false` or indexing is not enabled. Optional T2: when indexing is enabled, offer retry only when `retryable = true`, and handle 409 and 503 responses as recoverable states. | M4a.3; optional M4a.4 | T0 UI evidence; optional T2 API and UI evidence |
| M4A-FR-007 | Required T0: mock analysis must run for the selected resume/job pair and display `mode = mock` with `alignment_score = null`, labelled as synthetic deterministic output and not genuine AI assessment. It must not make a hiring prediction, an employability guarantee, or an unsupported skill inference. | M4a.2, M4a.3 | API smoke; browser walkthrough |
| M4A-FR-007A | Optional T3 coverage split from M4A-FR-007: AI analysis behaviour may be verified only under the separately approved live Bedrock configuration. Any displayed `alignment_score` must follow the API contract as a 0–100 alignment percentage, not a hiring probability or employability guarantee. | Optional; M4a.4 | T3 evidence |
| M4A-FR-008 | Analysis results must group requirements by classification and show evidence, explanation, and source metadata when present. | M4a.3 | Browser walkthrough |
| M4A-FR-009 | The UI must state that the alignment score is not a probability of being hired and that AI output requires human review. | M4a.3 | Copy inspection; browser walkthrough |
| M4A-FR-010 | Chat must require the current analysis for the selected pair and must reject missing, stale, altered, forged, or mismatched analyses. | M4a.2, M4a.3 | API tests; browser stale scenario |
| M4A-FR-011 | Chat must display evidence and, when supplied, `retrieval` metadata and `cited_chunk_ids`, distinguishing cited excerpts from other retrieved excerpts. | M4a.3 | API test; optional T2 walkthrough |
| M4A-FR-012 | Deleting a document must require confirmation, then remove it from the list and clear affected selections, results, and chat. | M4a.3 | Browser walkthrough |
| M4A-FR-013 | Every upload, list, analysis, chat, delete, and indexing action must expose a loading state, a recoverable error message, and the next action. | M4a.3 | Browser walkthrough of forced errors |
| M4A-FR-014 | The UI must disclose the active mode and the limitations of mock output on the page, in results, and in chat. | M4a.3 | Copy and browser evidence |
| M4A-FR-015 | Chat must not switch documents implicitly; an explicit other-job request must produce a refusal or guidance response with no fabricated evidence. | M4a.2, M4a.3 | API test; browser walkthrough |
| M4A-FR-016 | The required T0 UI must explain, after a backend restart and browser reload, that in-memory documents and process-local analyses were lost, and must not present stale state as if it still exists. The demo documentation must also record that PostgreSQL mode changes only document persistence. | M4a.1, M4a.3, M4a.4 | C.5 restart evidence; documentation review; optional T1 |

### G.2 Non-functional requirements

| ID | Requirement | Phase | Verification |
| --- | --- | --- | --- |
| M4A-NFR-001 | The required tier must bind to loopback, use development identity only, and reject forwarding headers. | M4a.2, M4a.3 | Start commands; identity tests; Vite test |
| M4A-NFR-002 | The required tier must make no AWS, external embedding, or paid provider calls. | M4a.2, M4a.4 | Configuration review; logs; no-credential run |
| M4A-NFR-003 | Evidence must be reproducible from the recorded commit, commands, and environment. | M4a.1–M4a.5 | Evidence bundle review |
| M4A-NFR-004 | Interactive controls must have labels, keyboard access, visible focus, status announcements, and alert announcements; destructive actions must be confirmable. | M4a.3 | Browser and accessibility inspection |
| M4A-NFR-005 | Actions must prevent duplicate submissions while pending and must not leave the UI permanently locked after an error. | M4a.3 | Browser walkthrough; code review |
| M4A-NFR-006 | Only synthetic documents may be uploaded; no credentials or real candidate data may appear in logs, screenshots, or evidence. | M4a.1–M4a.5 | Evidence review |
| M4A-NFR-007 | M4a must not break the existing API contract or require a database migration. | M4a.2, M4a.3 | Contract tests; migration review |
| M4A-NFR-008 | Requirements, phases, and acceptance criteria must remain traceable by ID, with each acceptance criterion linked to evidence. | M4a.1–M4a.5 | Document review |
| M4A-NFR-009 | No new infrastructure, orchestration framework, vector database, external embedding provider, or frontend framework may be added. Dependencies require separate approval. | M4a.1–M4a.5 | Diff review |
| M4A-NFR-010 | Mock, PostgreSQL-backed, and live output must remain visibly separate; no evidence may upgrade a lower tier's claim. | M4a.1–M4a.5 | Evidence review |

### G.3 Traceability summary

| Requirement | Acceptance criteria |
| --- | --- |
| M4A-FR-001 | M4A-AC-002, M4A-AC-018 |
| M4A-FR-002 | M4A-AC-003, M4A-AC-004 |
| M4A-FR-002A | M4A-AC-027, M4A-AC-028 |
| M4A-FR-003 | M4A-AC-004, M4A-AC-017 |
| M4A-FR-004 | M4A-AC-004, M4A-AC-008 |
| M4A-FR-005 | M4A-AC-005 |
| M4A-FR-005A | M4A-AC-020 |
| M4A-FR-006 | M4A-AC-005, M4A-AC-020 |
| M4A-FR-007 | M4A-AC-007, M4A-AC-008, M4A-AC-010 |
| M4A-FR-007A | M4A-AC-021 |
| M4A-FR-008 | M4A-AC-009 |
| M4A-FR-009 | M4A-AC-010 |
| M4A-FR-010 | M4A-AC-012 |
| M4A-FR-011 | M4A-AC-014, M4A-AC-015 |
| M4A-FR-012 | M4A-AC-006 |
| M4A-FR-013 | M4A-AC-016, M4A-AC-017 |
| M4A-FR-014 | M4A-AC-010, M4A-AC-011 |
| M4A-FR-015 | M4A-AC-013 |
| M4A-FR-016 | M4A-AC-017, M4A-AC-019 |
| M4A-NFR-001 | M4A-AC-002, M4A-AC-018 |
| M4A-NFR-002 | M4A-AC-018 |
| M4A-NFR-003 | M4A-AC-001, M4A-AC-022 |
| M4A-NFR-004 | M4A-AC-006, M4A-AC-026 |
| M4A-NFR-005 | M4A-AC-017, M4A-AC-026 |
| M4A-NFR-006 | M4A-AC-022 |
| M4A-NFR-007 | M4A-AC-001, M4A-AC-024 |
| M4A-NFR-008 | M4A-AC-023 |
| M4A-NFR-009 | M4A-AC-024 |
| M4A-NFR-010 | M4A-AC-010, M4A-AC-022 |

---

## H. Acceptance criteria

Each criterion is testable. Do not mark one complete without the named evidence. `Required` means required for M4a completion. `Optional` means recorded only if the tier is approved and run.

### H.1 Baseline and startup

| ID | Criterion | Evidence | Required |
| --- | --- | --- | --- |
| M4A-AC-001 | At the recorded commit, `git status --short` is clean apart from the M4a specification/evidence files, `git diff --check` exits 0, and the backend test summary is recorded exactly. | Git output; pytest summary | Yes |
| M4A-AC-002 | Backend and frontend start with the documented commands; `/api/health` and `/api/ready` return 200; Vite binds `127.0.0.1` and rejects a `0.0.0.0` override. | Command output; `npm test`; HTTP responses | Yes |

### H.2 Document journey

| ID | Criterion | Evidence | Required |
| --- | --- | --- | --- |
| M4A-AC-003 | Uploading the three UTF-8 TXT synthetic files yields one resume and two jobs, each with chunks > 0 and type-correct metadata. | API responses; browser screenshot or recording | Yes |
| M4A-AC-004 | The document list shows both jobs after the second job upload, and both remain selectable. | Browser evidence | Yes |
| M4A-AC-005 | In T0, upload and indexing responses report `not_requested` with `retryable = false`; the UI presents this as `Vector indexing not enabled`, does not present it as failed or pending, and offers no retry. | API response; UI evidence | Yes |
| M4A-AC-006 | A delete action asks for confirmation naming the file; cancelling leaves the document; confirming returns 204 and clears affected state. | Browser evidence; API status | Yes |
| M4A-AC-027 | Optional PDF verification: uploading one synthetic PDF through the real extraction path yields a document with type-correct metadata and extracted chunks > 0. Multipart acceptance alone does not satisfy this criterion. | PDF-specific API response | Optional |
| M4A-AC-028 | Optional DOCX verification: uploading one synthetic DOCX through the real extraction path yields a document with type-correct metadata and extracted chunks > 0. Multipart acceptance alone does not satisfy this criterion. | DOCX-specific API response | Optional |

### H.3 Analysis journey

| ID | Criterion | Evidence | Required |
| --- | --- | --- | --- |
| M4A-AC-007 | Analysing the first job returns 200 with `mode = mock`, `alignment_score = null`, and at least one requirement; the UI shows `LOCAL MOCK PREVIEW`, no percentage, and copy stating the output is synthetic and deterministic, not genuine AI assessment, a hiring prediction, or an employability guarantee. | API response; UI evidence | Yes |
| M4A-AC-008 | Analysing the second job returns a result bound to the second job ID; the first job's result is not displayed as the second job's result. | API responses; UI evidence | Yes |
| M4A-AC-009 | Requirement groups show full/partial/missing counts and evidence/explanation text; mock evidence is labelled as a shared word, not a skill assessment. | UI evidence | Yes |
| M4A-AC-010 | No mock screen, log, or report describes the output as AI analysis, model quality, or a hiring prediction. | Copy and evidence review | Yes |

### H.4 Chat journey

| ID | Criterion | Evidence | Required |
| --- | --- | --- | --- |
| M4A-AC-011 | Chat on the current pair returns 200, displays the answer and evidence, and labels mock chat as illustrative and unreliable. | API response; UI evidence | Yes |
| M4A-AC-012 | Submitting a stale or mismatched analysis returns 409, and the UI presents reanalysis guidance instead of a generic failure. | API response; UI evidence | Yes |
| M4A-AC-013 | A question that names another uploaded job returns 200 guidance with no evidence, and the UI does not display it as an answer about the current job. | API response; UI evidence | Yes |
| M4A-AC-014 | In lexical/mock mode the UI does not fabricate `retrieval` or citations; if `retrieval` is null and `cited_chunk_ids` is empty, it shows no citation claim. | UI evidence; code review | Yes |
| M4A-AC-015 | In an approved hybrid tier, the UI displays retrieval relevance status and cited excerpts distinctly from other retrieved excerpts. | Optional T2 evidence | Optional |

### H.5 Errors, persistence, and mode boundaries

| ID | Criterion | Evidence | Required |
| --- | --- | --- | --- |
| M4A-AC-016 | Unsupported, empty, and unreadable uploads show actionable messages matching 415, 422, and 413/validation responses; missing documents show 404 guidance. | Forced-error browser evidence; API responses | Yes |
| M4A-AC-017 | Following C.5, a backend stop makes pending actions fail with a clear recoverable error; after restart and browser reload the UI shows an empty document list, no stale document, analysis, or chat state, and clear guidance that in-memory documents and process-local analyses were lost. A subsequent action either works normally or fails with clear, recoverable guidance. | C.5 browser evidence; API response after reload | Yes |
| M4A-AC-018 | The required tier runs without AWS credentials and produces no live provider or embedding call. | Configuration; logs; no-credential run | Yes |
| M4A-AC-019 | An approved PostgreSQL lexical run preserves documents across backend restart, and the evidence is labelled PostgreSQL-backed, not live AI. | Optional T1 evidence | Optional |
| M4A-AC-020 | An approved hybrid run records `pending`, `indexed`, `partial`, and `failed` indexing states from actual API responses, with expected/indexed counts and retry offered only when `retryable = true`, plus retrieval metadata and citation behaviour, without claiming live model quality. States not observed are recorded as not verified, not fabricated; failures are reported, not hidden. | Optional T2 evidence | Optional |
| M4A-AC-021 | An approved Bedrock run is recorded separately with model, region, synthetic inputs, limits, token usage, and outcome; any AI `alignment_score` is presented as a 0–100 alignment percentage, not a hiring probability. It is not required for M4a completion. | Optional T3 evidence | Optional |

### H.6 Review and evidence

| ID | Criterion | Evidence | Required |
| --- | --- | --- | --- |
| M4A-AC-022 | Every required criterion has evidence linked from the evidence section, and no optional criterion is presented as passed without having run. | Evidence index review | Yes |
| M4A-AC-023 | Every FR has at least one AC, every phase has a review gate, and no phase depends on an unapproved tier. | Traceability table review | Yes |
| M4A-AC-024 | The final diff contains only intended documentation or approved phase files; `git diff --check` passes; no commit or push has occurred. | Git output | Yes |
| M4A-AC-025 | The backend mypy baseline is recorded; M4a does not claim a green mypy run and introduces no new errors in touched backend code. | Before/after mypy output | Yes |
| M4A-AC-026 | The H.7 accessibility checklist is completed for upload, selection, analysis, chat, and the delete confirmation: keyboard-only operation works, tab order is logical, focus is visible, controls activate with Enter or Space, both delete confirmation paths work, and status/alert changes are announced. Screen-reader checks are recorded only when actually performed; if no suitable screen reader is available, record the limitation and leave this criterion unverified rather than marking it passed. | H.7 checklist; browser evidence; recorded limitations | Yes |

### H.7 Accessibility verification procedure for M4A-AC-026

Run this procedure on the required T0 canonical journey. Use the browser's built-in accessibility tree or an installed screen reader only if one is already available. Do not add a test framework, dependency, or infrastructure for this checklist.

| Check | Procedure | Pass condition | Required evidence |
| --- | --- | --- | --- |
| Keyboard-only journey | With the pointer unused, complete upload, selection, analysis, chat, and delete. | Every step is reachable and completable from the keyboard. | Step-by-step result and browser name/version. |
| Logical tab order | Tab forward and backward through the page in both directions. | Focus follows the visual and task order; no trap and no unreachable control. | Recorded tab sequence or short recording. |
| Visible focus | Move focus to every interactive control. | Each focused control has a clearly visible focus indicator. | Screenshot or recording of representative controls. |
| Keyboard activation | On buttons, selectors, and the confirmation controls, press Enter or Space as appropriate. | The control performs its labelled action exactly once and does not submit or delete unexpectedly. | Result for each control type. |
| Delete confirmation, cancel path | Start delete, then cancel with the keyboard. | Focus reaches the confirmation, cancel leaves the document present, and focus returns sensibly. | Result and screenshot or recording. |
| Delete confirmation, confirm path | Start delete, then confirm with the keyboard. | Confirmation names the file, deletion returns 204, and focus moves to a sensible location after the list updates. | Result and API status. |
| Loading, error, and result announcements | Trigger a loading state, a forced error, and a successful analysis result. | Each status change is exposed in a status or alert region with useful text; nothing changes silently. | Result and accessibility-tree or screen-reader output. |
| Screen-reader identification | If a screen reader is available, traverse the main controls, labels, and status changes. | Controls have accessible names, form fields have labels, and status changes are announced. | Screen-reader name/version and observed output. If unavailable, record the limitation. |

Evidence rules:

- Record the reviewer, date, operating system, browser name and version, and assistive technology name and version when used.
- Record each check as passed, failed, or not verified. A check that was not performed stays not verified.
- Do not claim screen-reader verification when no screen-reader run occurred. Record the limitation and leave the screen-reader check unverified rather than marking M4A-AC-026 passed.
- A failure is recorded with the observed behaviour and the next action; it is not waived by another check passing.

---

## I. Phase plan

Each phase is independently reviewable. A phase starts only when its dependencies and any named open decisions are approved.

### I.1 M4a.1 — Specification

| Field | Detail |
| --- | --- |
| Objective | Define the verified baseline, canonical journey, contracts, requirements, evidence boundaries, phases, and acceptance criteria. |
| Scope | This document only. |
| Exclusions | Application source, tests, fixtures, configuration, dependencies, schema, ADRs, commits, pushes, live calls. |
| Dependencies | None beyond the verified baseline. |
| Likely files | `docs/m4a-verified-synthetic-demo-path.md` |
| Tests and evidence | Baseline commands already recorded in B.3; document review; link check. |
| Acceptance criteria | M4A-AC-001, M4A-AC-023, M4A-AC-024, M4A-AC-025 |
| Definition of Done | Owner/reviewer accepts the scope, tiers, requirements, phases, and open decisions; no application file changed. |
| Review gate | Owner review of this specification before M4a.2 or M4a.3 starts. |

### I.2 M4a.2 — Backend and integration readiness

| Field | Detail |
| --- | --- |
| Objective | Prove the existing API supports the canonical journey and record the required and optional backend evidence without changing the contract. |
| Scope | Run the backend suite; add or adjust journey-level API tests only if needed; run optional PostgreSQL integration when approved; record exact commands and outputs. |
| Exclusions | New endpoints, schema migrations, dependency changes, live Bedrock, live Titan embeddings, provider rewrites, scoring changes. |
| Dependencies | M4a.1 accepted; API contract confirmed; OD-002 and OD-008 accepted in J.2 (OD-009 accepted for TXT-only required T0 / optional PDF/DOCX verification). Implementation authorization still required before code changes. |
| Likely files | `backend/tests/test_api.py` (journey coverage only if missing), `docs/m4a-verified-synthetic-demo-path.md` evidence section; optional execution of `backend/tests/test_catalog.py`, `backend/tests/test_postgres_integration.py`, and `backend/tests/test_postgres_retrieval.py` when their opt-in guards are satisfied. |
| Tests and evidence | `python -m pytest -q`; `python -m ruff check .`; `python -m mypy app` before/after; optional T1 integration commands from [rag.md](rag.md); API journey transcript. |
| Acceptance criteria | M4A-AC-001, M4A-AC-003, M4A-AC-007, M4A-AC-010, M4A-AC-012, M4A-AC-013, M4A-AC-018, optional M4A-AC-019/M4A-AC-020/M4A-AC-027/M4A-AC-028 |
| Definition of Done | Required API evidence passes; no contract change; optional tiers are either recorded or explicitly not run; no new mypy errors in touched code. |
| Review gate | Backend reviewer checks evidence, contract diffs, and tier labels before M4a.4. |

### I.3 M4a.3 — Frontend journey

| Field | Detail |
| --- | --- |
| Objective | Close the verified frontend gaps so the canonical journey is understandable, safe, and honest in the browser. |
| Scope | Extend API types; surface indexing status and retry correctly; add delete confirmation; preserve retrieval and citations; improve loading, empty, and error states; remove or make explicit automatic replacement. |
| Exclusions | New router, state library, component library, browser-test framework, new dependencies, authentication, multi-user behaviour, redesign. |
| Dependencies | M4a.1 accepted; API contract confirmed; OD-002, OD-003, OD-004, OD-006, and OD-007 accepted in J.2. M4a.3 may run in parallel with M4a.2 after implementation authorization. |
| Likely files | `frontend/src/api.ts`, `frontend/src/main.tsx`, `frontend/src/style.css`; `frontend/vite.config.test.mjs` only if the loopback test needs extension. |
| Tests and evidence | `npm.cmd test`; `npm.cmd run build`; `npx.cmd tsc --noEmit -p tsconfig.json`; browser walkthrough checklist; forced-error evidence. |
| Acceptance criteria | M4A-AC-002, M4A-AC-004, M4A-AC-005, M4A-AC-006, M4A-AC-008, M4A-AC-009, M4A-AC-011, M4A-AC-014, M4A-AC-016, M4A-AC-017, M4A-AC-026 |
| Definition of Done | Required UI criteria pass in T0; no new dependency; loopback guard and mock labels preserved; build and type-check pass. |
| Review gate | Frontend reviewer checks browser evidence, copy, accessibility, and diff scope before M4a.4. |

### I.4 M4a.4 — End-to-end synthetic demo

| Field | Detail |
| --- | --- |
| Objective | Execute the canonical journey in the browser on the approved tier and capture a coherent evidence bundle. |
| Scope | T0 walkthrough; optional approved T1/T2/T3 runs; screenshots or recordings; API transcript; environment record. |
| Exclusions | Live calls without separate approval; production deployment; real data; performance or security certification. |
| Dependencies | M4a.2 and M4a.3 review gates passed; approved tier and environment. M4a.4 waits for both. |
| Likely files | Evidence appended to this document or stored in an approved evidence location; no application source changes unless a defect is separately approved. |
| Tests and evidence | Full journey checklist from C.3; API statuses; UI states; logs without secrets; optional tier records. |
| Acceptance criteria | All required ACs from H.1–H.7; optional ACs only if run |
| Definition of Done | A reviewer can reproduce the demo from the recorded commands and evidence; every required AC is supported; no tier confusion. |
| Review gate | End-to-end review with the owner or delegate before M4a.5. |

### I.5 M4a.5 — Evidence and readiness review

| Field | Detail |
| --- | --- |
| Objective | Audit the evidence, resolve contradictions, and decide whether M4a is ready to close. |
| Scope | Evidence index; traceability check; contradiction and grounding review; `git diff --check`; final Git state; residual-risk record. |
| Exclusions | New implementation, new live calls, commit, push, merge, branch changes. |
| Dependencies | M4a.4 complete. |
| Likely files | This document's evidence and readiness sections only. |
| Tests and evidence | Link check; AC-to-evidence audit; `git diff --check`; `git status --short`; final commit SHA. |
| Acceptance criteria | M4A-AC-022, M4A-AC-023, M4A-AC-024, M4A-AC-025 |
| Definition of Done | Every required AC has evidence; optional claims are labelled; no mock-as-live claim; final diff is clean and reviewable. |
| Review gate | Final owner sign-off. M4a is not complete until this gate passes. |

### I.6 Phase dependency graph

```text
M4a.1 Specification approval
        |
        +-----------------------------+
        |                             |
        v                             v
M4a.2 Backend and             M4a.3 Frontend journey
integration readiness
        |                             |
        +--------------+--------------+
                       |
                       v
        M4a.4 End-to-end synthetic demo
                       |
                       v
        M4a.5 Evidence and readiness review
```

Dependency conditions:

- M4a.1 specification approval precedes any M4a.2 or M4a.3 implementation.
- M4a.2 and M4a.3 may proceed in parallel only after M4a.1 approval, confirmation of the API contract in section D, and resolution or explicit deferral of the relevant owner decisions in J.2. OD-001 through OD-009 are now accepted in J.2 (2026-12-07); implementation authorization is still required before any M4a.2/M4a.3 code work starts.
- M4a.2 does not wait for M4a.3, and M4a.3 does not wait for M4a.2. Both must use the confirmed API contract.
- M4a.4 depends on both M4a.2 and M4a.3 passing their review gates.
- M4a.5 depends on M4a.4.

The diagram and this list are the authoritative dependency model. The phase tables in I.1–I.5 restate the same conditions.

---

## J. Risks, open decisions, and readiness review

### J.1 Risk register

| ID | Risk | Impact | Mitigation | Phase |
| --- | --- | --- | --- | --- |
| M4A-R-001 | Mock output is mistaken for AI analysis or model quality. | Misleading demo; credibility loss. | Mandatory labels; mode field; evidence review; no tier inflation. | All |
| M4A-R-002 | Automatic `replaces_document_id` invalidates the first job's analysis during multi-job upload. | Confusing stale-chat failure. | Make replacement explicit or stop sending it for add-job; test both jobs. | M4a.2, M4a.3 |
| M4A-R-003 | Memory-mode data loss on backend restart looks like a bug. | Reviewer cannot reproduce. | Empty-state copy; C.5 restart and browser-reload test; documented limitation; optional T1 persistence evidence. | M4a.3, M4a.4 |
| M4A-R-004 | PostgreSQL integration is unavailable or misconfigured. | Optional evidence missing. | Keep T1 optional; use documented disposable container and opt-in guards; never fake a pass. | M4a.2 |
| M4A-R-005 | Hybrid mode silently requires live Titan calls. | Unapproved cost or network use. | Treat T2 as live; separate approval; no default enablement. | M4a.1–M4a.4 |
| M4A-R-006 | Existing mypy errors are mistaken for M4a regressions. | Review noise. | Record baseline exactly; no new errors in touched backend code. | M4a.2 |
| M4A-R-007 | No frontend component test harness. | UI regressions undetected. | Build/type-check plus structured manual checklist; decide separately whether to add tooling. | M4a.3 |
| M4A-R-008 | Synchronous upload and analysis appear frozen. | Poor demo experience. | Global pending state, disabled controls, clear status text, no duplicate submissions. | M4a.3 |
| M4A-R-009 | Delete is a one-click destructive action. | Accidental data loss. | Confirmation dialog with filename and consequence. | M4a.3 |
| M4A-R-010 | Stale or mismatched analysis is presented as a real answer. | Contract violation; misleading output. | Server 409; client reanalysis guidance; test stale path. | M4a.2, M4a.3 |
| M4A-R-011 | CORS or API base mismatch blocks the browser. | Demo cannot start. | Document exact local origins and restart requirements. | M4a.2, M4a.4 |
| M4A-R-012 | Evidence includes secrets or real personal data. | Privacy breach. | Synthetic-only rule; log and screenshot review. | All |
| M4A-R-013 | Optional tier evidence is later cited as required-tier proof. | False readiness claim. | Tier table; evidence labels; final audit. | M4a.5 |
| M4A-R-014 | Scope creep into auth, deployment, or architecture. | Milestone stalls. | Explicit exclusions and review gates. | All |

### J.2 Owner decisions (M4A-OD-001 through M4A-OD-009; OD-001 through OD-009)

**Owner decision record (2026-12-07):** The owner accepted all nine recommended defaults (`OD-001` through `OD-009: ACCEPT`). This records the decisions only. **Implementation authorization is NOT granted.** M4a.2/M4a.3 implementation, application source/test/dependency/architecture changes, and commit/push remain unauthorized until explicitly approved.

OD-001 through OD-008 are the original eight owner decisions. OD-009 records the file-format scope choice requested by the M4a.1 review. The "Accepted decision" column below is the owner-approved decision; it matches the reviewed recommendation for each item.

| ID | Decision | Status | Accepted decision (owner, 2026-12-07) | Blocks | Decision owner |
| --- | --- | --- | --- | --- | --- |
| M4A-OD-001 | Is T1 PostgreSQL evidence required for M4a completion? | Accepted | T0 memory mode is sufficient for M4a completion; T1/T2/T3 remain optional and separately approved. | M4a.4 | Owner |
| M4A-OD-002 | Should the frontend stop sending `replaces_document_id` for ordinary uploads? | Accepted | Adding another job must not silently replace or invalidate an existing job; offer replacement only as an explicit action. | M4a.3 | Owner/product |
| M4A-OD-003 | How should indexing and retry be shown in T0 where indexing is not enabled? | Accepted | Show `not_requested` as "Vector indexing not enabled"; hide retry when `retryable = false`. | M4a.3 | Frontend reviewer |
| M4A-OD-004 | Should M4a add a frontend unit/component test framework? | Accepted | Do not add a frontend test framework in M4a; use build, type-check, and the H.7 checklist. Revisit separately. | M4a.3 | Owner |
| M4A-OD-005 | Where should evidence live? | Accepted | Keep the evidence index in this specification initially; use a separate evidence directory only with separate approval. | M4a.4 | Owner |
| M4A-OD-006 | Native browser confirmation or an in-page confirmation? | Accepted | Use an accessible in-page confirmation with explicit cancel and confirm paths. | M4a.3 | Frontend reviewer |
| M4A-OD-007 | How should cited excerpts differ from retrieved excerpts? | Accepted | Badge cited chunks and keep the full evidence list under a disclosure. | M4a.3 | Frontend reviewer |
| M4A-OD-008 | Is the current mock requirement count and wording acceptable for the demo script? | Accepted | Treat counts as observations, not fixed product behaviour; assert non-empty, stable structure. | M4a.2 | Backend reviewer |
| M4A-OD-009 | Is the required T0 file-format scope limited to UTF-8 TXT, with PDF/DOCX only optional verification? | Accepted | Required T0 uses UTF-8 TXT only; PDF and DOCX remain existing capabilities verified optionally under M4A-AC-027 and M4A-AC-028. | Optional format verification in M4a.2; M4a.4 | Owner/product |

### J.3 Readiness review checklist

Review this document against these questions before starting M4a.2 or M4a.3.

- [ ] Does every claimed capability cite code or a run?
- [ ] Are mock, PostgreSQL-backed, hybrid, and live-Bedrock claims separated?
- [ ] Does any mock output imply AI quality or a hiring decision?
- [ ] Does any phase require an unapproved live call, dependency, migration, or architecture change?
- [ ] Does every FR have at least one AC?
- [ ] Does every AC have named evidence or an explicit optional label?
- [ ] Are required T0 indexing behaviour and optional T2 state coverage separated?
- [ ] Is the required T0 file scope limited to UTF-8 TXT, with PDF/DOCX only optional?
- [ ] Is required mock analysis separated from optional T3 AI behaviour?
- [ ] Does C.5 define restart and browser reload without implying that memory-mode data survives?
- [ ] Does the phase diagram communicate the same parallel M4a.2/M4a.3 model as the prose?
- [ ] Is the H.7 accessibility procedure repeatable, with evidence and limitations?
- [x] Are OD-001 through OD-009 recorded with explicit owner approval status in J.2? (Accepted by owner 2026-12-07; implementation authorization not granted.)
- [ ] Are API assumptions traced to `main.py` and `models.py`?
- [ ] Can each phase be reviewed independently?
- [ ] Is the `replaces_document_id` behaviour described accurately?
- [ ] Is the mypy baseline stated honestly?
- [ ] Does the plan preserve loopback-only startup and development identity?
- [ ] Does `git diff --check` pass with only intended documentation changes?

### J.4 Definition of M4a completion

M4a is complete only when:

1. M4a.1 is accepted.
2. M4a.2 and M4a.3 pass their review gates, in either order or in parallel.
3. The T0 canonical journey passes in the browser.
4. Every required AC in section H has linked evidence.
5. Optional tiers are either recorded with their labels or explicitly marked not run.
6. M4a.5 records the final Git state and confirms no commit or push occurred without authorization.
7. No mock result is presented as live AI quality.

### J.5 Change control

- Application source, tests, fixtures, API contracts, schema, dependencies, configuration, and ADRs are unchanged by M4a.1.
- `skillbridge-rag-review.patch` was unchanged at the M4a.1 baseline; it was later removed as an unused review artifact.
- No environment variable or credential was changed.
- No migration, live Bedrock call, live Titan call, or external embedding call was made.
- This document is the only M4a.1 deliverable.

---

## Appendix: verification command reference

Run from `backend` unless noted. These commands are copy-pasteable on Windows PowerShell; POSIX equivalents use the same Python and npm commands.

```powershell
python -m pytest -q
python -m ruff check .
python -m mypy app
python -m scripts.evaluate_benchmark
python -m scripts.evaluate_retrieval
python -m scripts.evaluate_chat
```

From `frontend`:

```powershell
npm.cmd test
npm.cmd run build
npx.cmd tsc --noEmit -p tsconfig.json
```

Optional PostgreSQL integration, only with explicit opt-in and a disposable test database, is documented in [rag.md](rag.md). It is not part of the required tier.

Optional live Bedrock or Titan runs require separate approval and must follow the limits and confirmations in [evaluation.md](evaluation.md) and [rag.md](rag.md). They are not part of the required tier.

---

## Appendix: evidence index

| Evidence | Location | Tier | Status |
| --- | --- | --- | --- |
| Baseline Git state | B.1 | — | Recorded |
| Backend tests, ruff, mypy | B.3 | T0 | Recorded |
| Frontend tests and build | B.3 | T0 | Recorded |
| Offline benchmark, retrieval, chat | B.3, B.4 | T0 | Recorded |
| API smoke observation | B.5 | T0 | Recorded |
| Browser canonical journey | M4a.4 evidence record, EV-M4A4-001 | T0 | Recorded (29/29 checks passed) |
| Backend restart and browser recovery | M4a.4 evidence record, EV-M4A4-009 | T0 | Recorded (real process stop/restart) |
| Accessibility checklist | M4a.4 evidence record, EV-M4A4-010, EV-M4A4-011 | T0 | Recorded for keyboard/focus/dialog/announcements; screen-reader check not verified |
| PDF format extraction | M4a.2, M4A-AC-027 | Optional format check | Optional, not run |
| DOCX format extraction | M4a.2, M4A-AC-028 | Optional format check | Optional, not run |
| PostgreSQL persistence | M4a.2, M4a.4 | T1 | Optional, not run |
| Hybrid indexing and citations | M4a.4 | T2 | Optional, not run |
| Live Bedrock analysis/chat | M4a.4 | T3 | Optional, not run |

No evidence row may be marked complete without an attached command output, log, screenshot, recording, or reviewer-signed checklist entry.

---

## Appendix: M4a.4 evidence record

This appendix records what M4a.4 actually observed. Nothing here upgrades a T0 observation to a T1, T2, or T3 claim.

### Execution record

| Item | Value |
| --- | --- |
| Execution date | 2026-12-08 |
| Repository / branch / HEAD | `SkillBridge` / `main` / `3155a844020c9c53a96ec45b8ba67add60eaac85` |
| Tier | T0 (memory store, lexical retrieval, mock provider) |
| Backend process | `python -m app.dev_server --reload` on `127.0.0.1:8000` (proxy headers disabled) |
| Frontend process | `npm.cmd run dev -- --port 5173 --strictPort` on `127.0.0.1:5173` |
| Environment variables | `LLM_PROVIDER=mock`, `ENVIRONMENT=development`, `CORS_ORIGINS=http://127.0.0.1:5173`, `DOCUMENT_STORE=memory`, `RETRIEVAL_MODE=lexical` |
| Synthetic inputs | `demo-data/sample-resume.txt`, `demo-data/sample-job.txt`, `demo-data/sample-job-2.txt` (UTF-8 TXT only) |
| Tool versions | Python 3.13.3, Node.js v22.12.0, npm 10.9.0, Chrome 158.0.8127.108 (headless, DevTools protocol), Windows (win32) |
| Browser control | Installed Chrome driven over the DevTools protocol by a Node script using only Node built-ins. No browser-automation package was installed or added to the project. |
| AWS credentials | None present; no live provider, Bedrock, or Titan call was made |

Method notes that qualify every browser artifact below:

- Interaction was real, not DOM inspection: mouse clicks were dispatched as input events at element coordinates, keyboard input as key events, and uploads through the actual file input (`DOM.setFileInputFiles`). The assertions read the live rendered page after each interaction.
- The native operating-system file picker cannot be opened or completed by this driver, so choosing a file was the one step performed programmatically through the browser's own file-input API rather than by clicking the picker. Every other journey step used ordinary clicks or keys.
- Chrome ran headless. Text selection, pointer hover styling, and OS-level window chrome were not exercised.

### Evidence index

| Evidence ID | Artifact | Requirements / AC | Method | Result | Limitations |
| --- | --- | --- | --- | --- | --- |
| EV-M4A4-001 | `evidence/m4a4/journey-run.log`, `evidence/m4a4/screenshots/01-…12-*.png`, `evidence/m4a4/cdp-journey.mjs` | M4A-FR-002, -003, -007, -008, -011, -012, -014, -015; AC-003, AC-004, AC-007, AC-009, AC-010, AC-011, AC-014 | Real browser journey, C.3 steps 1–12 plus a forced error | **29/29 checks passed** | Headless Chrome; native file picker bypassed; see method notes |
| EV-M4A4-002 | `evidence/m4a4/screenshots/03-…04-…07-*.png`, `08-mock-chat-second-job.png` | M4A-FR-002, -004; AC-004, AC-008 | Uploaded three files, confirmed both jobs retained and independently selectable; analysed and chatted on each | **Passed**: `sample-job.txt` and `sample-job-2.txt` both remained listed; selecting the second job cleared the first result and chat; each result/answer was bound to its own job | Ordinary upload sends no `replaces_document_id`, so no unrelated analysis was invalidated |
| EV-M4A4-003 | `evidence/m4a4/screenshots/04-two-jobs-retained.png`, `evidence/m4a4/api-transcript.txt` | M4A-FR-005, -006; AC-005 | UI read plus API response for upload and indexing | **Passed**: every document shows `Vector indexing not enabled.`; API returns `not_requested`, `indexed_chunks = 0`, `retryable = false`; no retry control is rendered anywhere | Optional T2 states (`pending`/`indexed`/`partial`/`failed`) are not produced by T0 and were not verified |
| EV-M4A4-004 | `evidence/m4a4/screenshots/05-mock-analysis-first-job.png`, `07-mock-analysis-second-job.png` | M4A-FR-007, -008, -009; AC-007, AC-009, AC-010 | Analyse the selected job, then read `LOCAL MOCK PREVIEW`, requirement groups, and copy | **Passed**: `mode = mock`, `alignment_score = null`, no percentage rendered, requirement groups labelled "Shared word found" / "No shared word found", copy states the output is not AI analysis and must be reviewed manually | Mock output only; no model quality claim |
| EV-M4A4-005 | `evidence/m4a4/screenshots/06-mock-chat-first-job.png`, `08-mock-chat-second-job.png`, `evidence/m4a4/api-transcript.txt` | M4A-FR-011, -014; AC-011, AC-014 | Ask a question on each analysed pair | **Passed**: answer labelled "Illustrative mock response for …"; wording states local mock preview, not AI analysis; `retrieval = null` and `cited_chunk_ids = []`; UI states "No excerpt is cited in this response" and lists retrieved excerpts under a disclosure with no citation badge | Cited-versus-retrieved badge behaviour is only observable in a hybrid tier, so the badge path itself remains unverified (AC-015 optional) |
| EV-M4A4-006 | `evidence/m4a4/screenshots/09-delete-confirmation.png`, `10-delete-cancelled-document-retained.png`, `11-after-delete-consistent-state.png`, `17-keyboard-after-delete.png` | M4A-FR-012; AC-006 | Open the delete dialog, cancel, reopen, confirm | **Passed**: dialog names the file and states the consequence; cancel retains the document; confirm removes it and clears the affected selection, result, and chat | None |
| EV-M4A4-007 | `evidence/m4a4/screenshots/12-forced-error-invalid-pdf.png` | M4A-FR-013; AC-016 | Upload a deliberately invalid PDF through the job card | **Passed**: `role="alert"` shows the 422 guidance ("…could not be processed. Check that it contains readable text… UTF-8 TXT…"); the document list was unchanged afterwards | Only the 422 path was forced; 415 and 413 were not triggered in the browser (415 is blocked by the client extension check, 413 needs an oversized file) |
| EV-M4A4-008 | `evidence/m4a4/api-transcript.txt` | M4A-FR-005, -006, -007, -010, -013, -015; AC-003, AC-005, AC-012, AC-013 | HTTP transcript against the running loopback backend | **Passed**: health/ready 200; uploads 200 with chunk counts 7/6/3; indexing `not_requested`; retry 409 `Embedding indexing is not enabled.`; analysis 200 `mock` with null score; chat 200 with `retrieval` null and empty citations; stale analysis 409; other-job question 200 with empty evidence; delete 204; chat on deleted job 404 | The transcript ran against a backend that already held the two documents from the recovery step, so its list count is 5 and the ids-match line is False by design |
| EV-M4A4-009 | `evidence/m4a4/restart-pre.log`, `restart-down.log`, `restart-after.log`, `evidence/m4a4/screenshots/18-…21-*.png`, `evidence/m4a4/cdp-restart.mjs` | M4A-FR-016, M4A-NFR-005; AC-017 | Upload three documents, analyse, chat, then stop the real backend process (`taskkill` on the server process tree), observe the browser, start a new backend process, reload | **Passed**: `/api/health` and `/api/ready` returned no response while stopped; the pending action failed with "Cannot reach the backend… then retry."; no stale result was shown; after restart and reload the list was empty with the memory-loss explanation and no document options, results, or chat; re-upload and a fresh analysis worked | T0 only. This demonstrates the documented loss; it is not PostgreSQL persistence evidence |
| EV-M4A4-010 | `evidence/m4a4/a11y-run.log`, `evidence/m4a4/screenshots/13-…17-*.png`, `evidence/m4a4/cdp-a11y.mjs` | M4A-NFR-004; AC-026 | Keyboard-only run with real key events: tab order, visible focus, arrow-key selection, Space activation, dialog focus trap, Escape, cancel, confirm | **25/25 checks passed**: logical tab order with one wrap; every focused control shows a visible indicator; selection changes with Arrow keys; Space activates analysis once; initial dialog focus on Cancel; Tab/Shift+Tab stay inside the dialog; Escape and Cancel retain the document and restore focus to the Delete trigger; Confirm deletes the named document and moves focus to the documents heading; the loading state is announced through `role="status"` | Programmatic `focus()` was used to position focus before the dialog and analysis checks; the analysis button is only reachable by tab once a resume and job are selected (correct disabled behaviour). Upload activation via the native keyboard file dialog was not exercised |
| EV-M4A4-011 | `evidence/m4a4/accessibility-tree.json`, `evidence/m4a4/accessibility-tree-dialog.json` | M4A-NFR-004; AC-026 | Chrome accessibility tree snapshot | **Passed** for names and roles: headings and the `main` landmark are exposed; every button, combobox, and textbox has an accessible name; the dialog exposes its title and consequence description | Chrome's tree is not a screen-reader run. No screen reader was available: NVDA is not installed and no Narrator binary is present, so the screen-reader sub-check of AC-026 is **not verified** |
| EV-M4A4-012 | Regression results recorded in section F of the M4a.4 report | M4A-AC-001, AC-025; M4A-NFR-009 | `python -m pytest -q`, `python -m ruff check .`, `python -m mypy app`, `npm.cmd test`, `npm.cmd run build`, `npx.cmd tsc --noEmit -p tsconfig.json`, `git diff --check` | **Passed**: 586 passed / 50 skipped; ruff clean; mypy 24 errors in 5 files (unchanged baseline); 5/5 frontend tests; build and `tsc --noEmit` clean; `git diff --check` exit 0 | The 50 skipped tests are the opt-in PostgreSQL integration tests; T1 was not run |

### Findings recorded by M4a.4

Non-blocking; no change was made for any of these.

1. The page `<footer>` sits inside `<main>`, so Chrome does not expose it as a `contentinfo` landmark. Its "does not make hiring decisions" copy is still readable; only the landmark role is missing. Correcting it would be a markup change outside M4a.4 integration scope.
2. `h2:focus { outline: none; }` removes the ring from programmatically focused headings. The heading is not in the tab order (`tabIndex = -1`), so keyboard users do not lose a focus indicator, and the site-wide `:focus-visible` ring still covers every interactive control.
3. Chrome draws its native focus ring on `<select>` controls (`outline: auto 1px`) rather than the 3 px white ring used elsewhere. The indicator is present and visible; the inconsistency is cosmetic.

No defect requiring a code change was found in `backend/tests/test_api.py`, `frontend/src/api.ts`, `frontend/src/main.tsx`, or `frontend/src/style.css`.

### H.7 checklist results

| Check | Result | Basis |
| --- | --- | --- |
| Keyboard-only journey | Partially verified | Upload, selection, analysis, the chat field, and the full delete flow were completed with key events; choosing the file itself used the browser file-input API because the native OS picker cannot be driven headlessly |
| Logical tab order | Verified | Recorded 8-stop order with a single wrap; disabled controls were correctly skipped |
| Visible focus | Verified | Every focused control reported a non-`none` outline while focus-visible |
| Keyboard activation | Verified | Space activated analysis once; Enter opened the dialog, activated Cancel, and confirmed deletion |
| Delete cancel path | Verified | Document retained; focus restored to the Delete trigger |
| Delete confirm path | Verified | Named document removed; notice "Deleted sample-job.txt."; focus on the documents heading |
| Loading, error, result announcements | Verified | The loading state was captured in a `role="status"` region; the 422 path used `role="alert"` |
| Screen-reader identification | Not verified | No screen reader is installed on this machine; Chrome's accessibility tree was used instead and is recorded separately |

### M4a.4 status

M4a.4 is **complete for the required T0 tier**, with one recorded limitation: the screen-reader sub-check of M4A-AC-026 could not be performed because no screen reader is installed. M4a.5 remains outstanding and is the next phase.
