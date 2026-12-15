# CI/CD

The project has one workflow: [`.github/workflows/ci.yml`](../.github/workflows/ci.yml).
It runs on every pull request and every push to `main`. It requires no AWS
credentials, calls no Bedrock endpoint, publishes no images, and deploys nothing.

## Permissions and security

- Workflow permission is `contents: read` only.
- It does not use `pull_request_target`; pull requests cannot access secrets.
- No repository or organization secrets are referenced.
- Third-party actions are pinned to major versions (`actions/checkout@v4`,
  `actions/setup-python@v5`, `actions/setup-node@v4`) consistent with the
  existing project convention. The gitleaks Docker image is pinned to the tag
  `v8.28.0`.
- `concurrency` cancels superseded runs on the same ref.

## Jobs

| Job | Purpose | Main steps |
| --- | --- | --- |
| `backend` | Offline backend quality gate | Install `backend/requirements-dev.txt`, Ruff, mypy, offline pytest (integration tests skip by default), three deterministic evaluation scripts |
| `backend-integration` | Real PostgreSQL/pgvector and Redis gate plus migrations | Service containers `pgvector/pgvector:pg17` on `127.0.0.1:5434` (`skillbridge_test`) and `redis:7-alpine` on `127.0.0.1:6379`; `alembic upgrade head`; full pytest with opt-in env vars; fails if any test is skipped |
| `frontend` | Frontend quality gate | `npm ci`, ESLint (`npm run lint`), TypeScript (`npm run typecheck`), node tests (`npm test`), production build (`npm run build`) |
| `docker` | Container configuration and runtime checks | Validate production-like, local, and Bedrock Compose configurations; build backend and frontend images; assert non-root UIDs 10001 and 101; smoke test backend `/api/health` and `/api/ready`; smoke test frontend root and a deep link; print logs on failure |
| `security` | Supply-chain and secret checks | `pip-audit` on `backend/requirements-dev.txt`; `npm audit --audit-level=high`; gitleaks working-tree scan with `--no-git` |

### Integration service configuration

`backend-integration` sets:

```text
POSTGRES_INTEGRATION_TEST_ENABLED=true
POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS=true
POSTGRES_INTEGRATION_TEST_DATABASE_URL=postgresql+psycopg://skillbridge:skillbridge_test_password@127.0.0.1:5434/skillbridge_test
REDIS_INTEGRATION_TEST_URL=redis://127.0.0.1:6379/15
REDIS_INTEGRATION_TEST_REQUIRED=true
```

The credentials above are disposable CI-only values and are not secrets for any
real environment. `REDIS_INTEGRATION_TEST_REQUIRED=true` makes an unreachable
Redis fail the suite instead of silently skipping it. The PostgreSQL fixture
already fails when integration testing is enabled without an explicit URL or
migration opt-in. After pytest, the job greps the summary and fails if any test
was skipped, so a service wiring error cannot produce a false green result.

The database migration step runs `python -m alembic upgrade head` once before
tests. The tests themselves run migrations inside isolated fixtures as well.

### Docker job details

The job uses the repository Dockerfiles and Compose files directly:

- Production-like config: `docker compose --env-file deploy/.env.example -f docker-compose.yml config -q`.
- Local overlay config: `docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.local.yml config -q`.
- Bedrock overlay config: same local files plus `-f docker-compose.bedrock.yml` with `AWS_DIR` set to a temporary existing path. Configuration validation does not mount credentials or call AWS.
- Images: `docker build -t skillbridge-backend:ci ./backend` and `docker build -t skillbridge-frontend:ci ./frontend`.
- Non-root check: `docker run --rm --entrypoint id <image> -u` must return `10001` for the backend and `101` for the frontend.
- Backend smoke run uses `ENVIRONMENT=development`, `LLM_PROVIDER=mock`, and validates `/api/health` and `/api/ready`.
- Frontend smoke run validates `GET /` and `GET /deep/link` (SPA fallback).
- Nothing is pushed to a registry.

## Security scanners and limitations

- **Python audit:** `pip-audit==2.10.1` against `requirements-dev.txt` (runtime plus dev pins). Fails on any advisory.
- **npm audit:** `npm audit --audit-level=high` against the lockfile. Currently reports 0 vulnerabilities.
- **Secret scan:** gitleaks scans the working tree with `--no-git --redact` (not a git history scan). The working repository tree contains test keys in `frontend/test/auth.test.mjs` generated inside tests only; this scan reported no findings locally.
- **Not configured:** container image CVE scanning, SBOM generation, code coverage thresholds, live provider smoke tests, deployment jobs, and hosted OIDC tests. No paid GitHub features (code scanning packs, Advanced Security) are assumed. Container image scanning is left as follow-up because base-image advisories change daily and need a maintained exception policy; dependency scanning covers the application pins.
- No scanner result is silently ignored. Findings fail the job.

## Reproducing CI locally

From the repository root:

```bash
# Backend offline
cd backend
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy app
python -m pytest -q
python -m scripts.evaluate_benchmark > /dev/null
python -m scripts.evaluate_retrieval > /dev/null
python -m scripts.evaluate_chat > /dev/null

# Frontend
cd ../frontend
npm ci
npm run lint
npm run typecheck
npm test
npm run build

# Compose validation
cd ..
docker compose --env-file deploy/.env.example -f docker-compose.yml config -q
docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.local.yml config -q

# Security (run from the repository root)
cd backend && python -m pip_audit -r requirements-dev.txt
cd ../frontend && npm audit --audit-level=high
cd ..
docker run --rm -v "$PWD:/repo:ro" zricethezav/gitleaks:v8.28.0 detect --source /repo --no-git --redact --no-banner
```

Integration tests reproduce locally by starting disposable services:

```bash
docker run -d --name sb-ci-pg -e POSTGRES_USER=skillbridge \
  -e POSTGRES_PASSWORD=skillbridge_test_password \
  -e POSTGRES_DB=skillbridge_test -p 5434:5432 pgvector/pgvector:pg17
docker run -d --name sb-ci-redis -p 6379:6379 redis:7-alpine
```

Then set the five environment variables listed above and run
`python -m alembic upgrade head` followed by `python -m pytest -q -rs`.

## Expected local result

With the upgraded pins and both disposable services running, the 2026-12-15
quality pass recorded:

- `742 passed, 66 skipped` offline.
- `808 passed, 0 skipped` with PostgreSQL 17/pgvector and Redis enabled.
- Ruff and mypy clean.
- Frontend: 36 tests passed at that pass and 39 after the follow-up UI fixes
  (retry-indexing client tests added); lint clean, type check clean, build
  succeeded.
- Docker: both images built; runtime checks passed.

Live Bedrock workflows and hosted OIDC are not part of CI and are not claimed to
have passed in this pass.
