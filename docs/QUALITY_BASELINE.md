# Quality Baseline

**Recorded:** 2026-12-15, before quality changes in this pass
**Branch:** `main`
**HEAD:** `3397b49630299356132a4bc0159324d0406cfc35`
**Working tree:** clean at baseline
**Remote:** `https://github.com/justinprabaharan/SkillBridge.git` (read only; no network calls made)

This file records what was actually executed on the baseline repository. A check
is listed as passed only when it was run in this pass. Historical claims in
existing documents are not treated as this pass's evidence.

## Environment

| Tool | Version |
| --- | --- |
| Python | 3.13.3 |
| Node.js | 22.12.0 |
| npm | 10.9.0 |
| Docker | 29.10.1 |
| Docker Compose | v5.8.1 |
| OS | Windows 11, Git Bash |

## Baseline command results

| Check | Command | Result |
| --- | --- | --- |
| Backend offline tests | `cd backend && python -m pytest -q` | **Passed:** 742 passed, 66 skipped, 6 warnings (27.81s) |
| Backend lint | `python -m ruff check .` | **Passed:** All checks passed |
| Backend type check | `python -m mypy app` | **Passed:** no issues in 25 source files |
| Frontend tests | `cd frontend && npm test` | **Passed:** 28 passed, 0 failed |
| Frontend production build | `npm run build` | **Passed:** `tsc -b && vite build`, 30 modules |
| Benchmark evaluation | `python -m scripts.evaluate_benchmark` | **Passed:** exit 0, 18 deterministic cases |
| Retrieval evaluation | `python -m scripts.evaluate_retrieval` | **Passed:** exit 0; lexical/hybrid/vector metrics printed |
| Chat evaluation | `python -m scripts.evaluate_chat` | **Passed:** exit 0, 5/5 contract cases |
| Production Compose config | `docker compose --env-file deploy/.env.example -f docker-compose.yml config -q` | **Passed:** exit 0 |
| Local Compose config | `docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.local.yml config -q` | **Passed:** exit 0 |
| Frontend dependency audit | `cd frontend && npm audit --audit-level=high` | **Passed:** 0 vulnerabilities |
| Backend dependency audit | `python -m pip_audit -r requirements.txt` | **Failed finding:** 50 advisories in 4 packages (`python-multipart` 12, `PyJWT` 22, `pytest` 2, `starlette` 14) |

## Baseline checks not executed

These were not part of the initial read-only baseline run. They were executed
after the changes and are recorded in `docs/ENGINEERING_QUALITY_REVIEW.md`:

- PostgreSQL/pgvector and Redis integration tests (66 skipped at baseline).
- Database migration execution against a live PostgreSQL 17 service.
- Docker image builds and container runtime smoke checks.
- GitHub Actions execution on GitHub (workflow changes are local only).
- Live Bedrock or hosted OIDC checks (forbidden by the task constraints; no AWS
  or identity provider credentials were used).

## Baseline findings separated from new failures

The baseline had no failing unit, lint, type, build, evaluation, or Compose
configuration check. Three existing defects were exposed by later inspection and
execution:

1. **Known dependency advisories:** the pinned backend packages had 50 known
   advisories. This was present at baseline and is not a regression; the later
   quality pass upgraded the affected pins and `pip-audit` reported no known
   vulnerabilities (see `docs/ENGINEERING_QUALITY_REVIEW.md`).
2. **Readiness health check mismatch:** `backend/Dockerfile` used `/api/health`
   (liveness only) while Compose used `/api/ready`.
3. **PostgreSQL version mismatch:** the PostgreSQL integration test requires
   PostgreSQL 17, while `docker-compose.yml` used `pgvector/pgvector:pg16`. The
   test was skipped at baseline, so this was latent until the integration suite
   was run against the Compose image.

No test failure was introduced by this baseline run.
