# Engineering Quality Review

**Date:** 2026-12-15
**Scope:** application code, API, authentication/authorization, RAG and AI
behavior, uploads, frontend, tests, Docker, GitHub Actions, and documentation.
**Constraints followed:** no commits, pushes, deployments, paid services, or
live Bedrock calls. No existing test, fixture, threshold, authentication rule, or
grounding rule was weakened.

## Executive summary

The existing architecture and security model are sound and were preserved.
The main gaps were in delivery quality: known dependency advisories, CI that did
not exercise PostgreSQL/Redis integration tests or Docker builds, a silent Redis
skip path, a readiness health-check mismatch in the backend image, a PostgreSQL
major-version mismatch between the integration test and Compose, development
tooling included in the production image, missing frontend lint/API tests, and
stale documentation.

All feasible P1 and P2 findings were fixed and verified. No P0 defect was found in
authentication, owner isolation, RAG grounding, or citation validation.

## Findings and fixes

| Severity | Finding | Root cause | Fix | Verification |
| --- | --- | --- | --- | --- |
| P1 | 50 known advisories in pinned backend dependencies: `PyJWT` 2.10.1 (22), `starlette` 0.41.3 (14), `python-multipart` 0.0.20 (12), `pytest` 8.3.4 (2) | Pins were old relative to 2026 advisories; `fastapi` 0.115.6 constrained `starlette` | Upgraded to `fastapi==0.168.1` (resolves `starlette==1.10.0`), `PyJWT[crypto]==2.15.1`, `python-multipart==0.0.34`, `pytest==9.2.0` | `pip-audit -r requirements-dev.txt`: no known vulnerabilities; full offline and integration suites pass |
| P1 | CI did not run PostgreSQL/pgvector or Redis integration tests, migrations, Docker builds, or security checks | Workflow only had offline backend and frontend jobs | Added `backend-integration`, `docker`, and `security` jobs; added frontend lint/typecheck steps | Local reproduction: 808 passed / 0 skipped with disposable PostgreSQL 17 and Redis; Docker builds and runtime checks pass |
| P1 | Redis integration tests skipped silently when Redis was unreachable, even in a configured CI job | Fixture always called `pytest.skip` on connection failure | Added `REDIS_INTEGRATION_TEST_REQUIRED=true` mode that fails instead; CI sets it and also fails on any skipped test in the integration job | Local required-mode run connected to Redis and passed; failure path is a hard failure |
| P1 | Backend image health check used `/api/health` (liveness), not `/api/ready` (readiness) | Dockerfile and Compose health checks diverged | Changed Dockerfile `HEALTHCHECK` to `/api/ready`; kept liveness endpoint separate | Built image returns 200 from `/api/ready`; Compose stack reported healthy |
| P1 | Integration test expects PostgreSQL 17 but `docker-compose.yml` used `pgvector/pgvector:pg16` | Test was skipped at baseline so version drift was hidden | Aligned Compose and CI service image to `pgvector/pgvector:pg17` | Ran integration suite against `pgvector/pgvector:pg17`: 808 passed; full local Compose stack started healthy |
| P2 | Backend runtime image shipped `ruff`, `mypy`, and `pytest` | All tools were pinned in `requirements.txt` used by the Docker build | Split runtime `requirements.txt` and development `requirements-dev.txt` (`-r requirements.txt` plus tools); CI and docs install the dev file | Built backend image: tools absent, runtime imports present, size reduced from 642 MB to 534 MB; full tests pass |
| P2 | Frontend had no linter or standalone type-check command; tests covered only auth/config | Tooling was not configured | Added ESLint 10 flat config with TypeScript rules, `npm run lint`, `npm run typecheck`, and `test/api.test.mjs` covering upload validation, network failure, 502 provider failure, malformed list, analysis binding, successful analysis, and 401 session clearing | `npm run lint`, `npm run typecheck`, `npm test` (36 passed), `npm run build` all pass |
| P2 | Documentation status counts and CI description were stale | Documentation described the earlier offline-only workflow | Updated README and `docs/DOCKER_DEPLOYMENT.md`; added quality, CI, and interview walkthrough documents | Documentation checked against executed results |

## Areas reviewed with no defect found

These areas were inspected against the code and existing tests. No change was
needed, and no security or grounding rule was relaxed.

### Backend architecture and API

- Routes in `backend/app/main.py` stay thin: request parsing, one service call,
  and HTTP error mapping. Provider, storage, retrieval, and prompt logic live in
  separate modules.
- Pydantic request/response models have strict constraints (`extra="forbid"`,
  bounded lengths, score invariants, evidence invariants). Validation errors are
  sanitized without echoing request values.
- Error mapping distinguishes `401/403` authentication, `404` non-enumerating
  owner/type mismatch, `409` stale analysis or document state, `413/415/422`
  upload and validation failures, `429` rate limiting, `502` provider or invalid
  model output, `503` storage/retrieval/Redis unavailability, and generic `500`.
- Request-size middleware enforces the limit for both declared and chunked
  bodies. Background work runs through `run_in_threadpool`; database and Redis
  clients are closed during lifespan shutdown.

### Authentication, authorization, and isolation

- Development identity is accepted only in development/test, only from a direct
  loopback peer, and only when forwarding headers are absent. Supplying a bearer
  token never falls back to development identity.
- OIDC verification checks signing algorithm allowlist, asymmetric keys, JWKS
  signature, issuer, expiry/not-before/issued-at with leeway, and either generic
  `aud` or Cognito `client_id` plus `token_use=access`. Production settings refuse
  to start with development identity or insecure configuration.
- Every document, indexing, analysis, chat, and delete route derives owner from
  the verified identity. Catalog and SQL queries filter by owner, active status,
  and current document version. Existing API/auth tests cover unauthenticated
  requests and cross-owner 404 behavior.

### RAG, generation, grounding, and abstention

- Analysis and chat output must parse against strict Pydantic schemas. JSON
  unfencing only removes one complete Markdown fence; all validation still runs
  afterwards. Repair is bounded to one attempt, is disabled for incomplete or
  unsupported-content outputs, and re-runs the full validation.
- Evidence references resolve against chunk IDs and offsets in the selected
  resume. Chat claims must cite chunk IDs present in retrieved evidence and in
  the matching document scope; anchors must appear in the cited quote.
- Absence claims use deterministic full-document search of the selected job and
  reject definitive wording such as "not required". Insufficient or uncertain
  evidence returns abstention text instead of generating an answer.
- Hybrid retrieval never silently falls back to mock or lexical-only behavior on
  query-embedding failure; it returns a retrieval-unavailable error. Provider
  failures return sanitized `502` responses with no mock fallback.
- The implementation is deterministic orchestration around structured model
  calls, not an autonomous agent or MCP system. Documentation does not claim
  otherwise.

### Uploads and ingestion

- Extension allowlist, size limit, request-size limit, PDF page limit, DOCX
  archive entry/size/expanded-size limits, extracted text limit, strict UTF-8
  decoding, and filename basename normalization are present.
- Processing failure leaves no document record because the catalog write happens
  after extraction and chunking succeed. Existing tests cover malformed and
  oversized inputs.

### Frontend

- API responses are validated at the client boundary. Error mapping distinguishes
  network, 401/403, 404, 409, 413, 415, 422, 502, and 503 responses. Mock analysis
  is labelled as a mock preview and never shows a numeric score. Loading, empty,
  and error states exist. Keyboard focus handling and delete confirmation are
  present from the recorded browser evidence. Added API tests cover network and
  provider failure paths and response validation.

## Remaining findings and limitations

| Severity | Item | Reason it remains |
| --- | --- | --- |
| P2 | No container image CVE scanner or SBOM in CI | Needs a maintained base-image exception policy; dependency audits cover application pins. Documented in `docs/CI_CD.md`. |
| P2 | No code coverage measurement | No coverage tool was part of the project; adding one would be a new development dependency without changing test behavior. |
| P2 | Frontend tests are node-level, not component or browser E2E | Existing browser evidence is historical; adding Playwright/Testing Library would add dependencies and CI time. |
| P2 | Live Bedrock and hosted OIDC remain unverified in this pass | Explicitly forbidden by the task constraints. |
| P3 | No metrics/tracing, load testing, backup/restore automation, ANN index, async embedding/analysis | Architectural/product follow-ups already documented in `README.md` and `docs/PRODUCTION_READINESS.md`. |

No blocked item prevented delivery of the required quality milestone.

## Follow-up presentation and UI cleanup (2026-12-15)

A final presentation pass on top of this review preserved the architecture,
grounding rules, security checks, and existing tests:

- Replaced the mock-only header notice in `frontend/src/main.tsx` with a
  mode-neutral result-mode explanation and corrected the empty-state copy so it
  does not claim all storage is memory-only.
- Wired the existing owner-scoped `POST /api/documents/{id}/indexing/retry`
  endpoint into the UI with a `retryIndexing` API client, response validation,
  409 handling, and a retry button when indexing status is `retryable`; added
  three frontend API tests, bringing the frontend suite to **39 passed**.
- Removed a stray `[TEMPLATE]` line from the root `.env.example` and rewrote
  `README.md` and the interview/deployment/readiness documentation for accurate
  product framing, current counts, historical dates, and valid links.

Backend offline counts remained **742 passed, 66 skipped**; the frontend lint,
typecheck, tests, production build, and Compose configuration checks passed.
