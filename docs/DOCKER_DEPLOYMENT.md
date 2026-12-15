# Docker Runbook and AWS Deployment Preparation

**Date:** 2026-12-15  
**Scope:** local Docker Compose verification and preparation for a future AWS
deployment. No AWS resource was provisioned, no deployment command was executed,
and no live Bedrock call was made in this pass.

| Status | Meaning |
| --- | --- |
| **IMPLEMENTED** | Files and configuration exist in the repository |
| **VERIFIED** | Executed locally and observed to work on 2026-12-15 |
| **NOT VERIFIED** | Implemented but not executed in this environment |
| **NOT IMPLEMENTED** | Out of scope or not built |

---

## 1. Initial Docker audit

The repository already had a controlled-pilot Compose stack, so it was improved
rather than replaced:

| Existing asset | Audit finding | Action |
| --- | --- | --- |
| `backend/Dockerfile` | Non-root, health check, one-shot migration separation; installed dependencies directly onto the runtime layer | Reworked as a two-stage virtualenv build; pinned Debian bookworm; explicit UID/GID; `STOPSIGNAL`; readiness health check `/api/ready`; runtime-only `requirements.txt`; no tests/caches copied |
| `backend/.dockerignore` | Ignored tests and `.env`, but not `.git`, caches, keys, `data/`, docs | Expanded |
| `frontend/Dockerfile` | Multi-stage build; served from `nginx:1.27-alpine` as root master on port 80; no non-root image | Switched to `nginxinc/nginx-unprivileged` on 8080; explicit UID 101; build args retained |
| `frontend/nginx.conf` | SPA fallback, CSP and cache policy already correct; listened on 80 | Listens on 8080 to match the unprivileged image |
| `frontend/.dockerignore` | Missing | Added |
| `docker-compose.yml` | Production-like stack with PostgreSQL/pgvector, Redis, one-shot migration, backend, frontend, Caddy. Backend had health check, frontend/proxy did not; local use required production OIDC and published 80/443 | Added frontend/backend/proxy health checks and health-based dependencies; added `VITE_DEV_IDENTITY`; kept the production path |
| `deploy/docker-compose.aws.yml` | Existing EC2/CloudFront demo overlay | Preserved; adjusted only for the frontend’s internal port |
| `deploy/Caddyfile`, `Caddyfile.cloudfront` | TLS edge and CloudFront origin routing | Updated frontend upstream from `:80` to `:8080` |
| Local Compose | Did not exist; the base stack was not usable for a no-IdP local demo | Added one optional local override and a local-only Caddyfile |
| Root `.env.example` | Did not exist | Added local-only template; real `.env` remains ignored |
| AWS target docs | Only an EC2/CloudFormation demo existed | Added this ECS Fargate/ECR/RDS/ElastiCache/S3/CloudFront preparation guide |

Uncommitted application and documentation changes from the prior reliability pass
were preserved. No file was reverted, and no Git history was changed.

---

## 2. Container architecture

```text
Browser
  │  http://localhost:8080 (local)  or  HTTPS (ALB / CloudFront)
  ▼
Caddy edge (proxy)
  ├── /api/*  ──► backend:8000  (FastAPI, Uvicorn, UID 10001)
  └── /*      ──► frontend:8080 (Nginx unprivileged, UID 101)

backend ──► db:5432    (pgvector/pgvector:pg17)
backend ──► redis:6379 (redis:7-alpine, password + AOF)
migrate ──► db         (one-shot `alembic upgrade head`, exit 0)
```

- Only the edge is published in the production-like stack (80/443). The local
  override publishes `127.0.0.1:8080` and `127.0.0.1:8000` only.
- PostgreSQL and Redis have no host ports in either stack.
- The database and Redis use named volumes (`skillbridge_db-data`,
  `skillbridge_redis-data`), so `docker compose down` preserves them.
- The backend and migration service use the same image. Migrations never run from
  the application startup path.

---

## 3. Local quick start

Prerequisites: Docker Desktop with Docker Compose v2.24+ (verified with Compose
v5.8.1 and Docker 29.10.1).

```bash
cp .env.example .env
# Edit the two local passwords if desired. Never commit .env.
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.local.yml ps
```

Open **http://localhost:8080**. Useful endpoints:

| URL | Purpose |
| --- | --- |
| `http://localhost:8080/` | React SPA |
| `http://localhost:8080/api/health` | Backend liveness through the edge |
| `http://localhost:8080/api/ready` | PostgreSQL readiness through the edge |
| `http://127.0.0.1:8000/docs` | FastAPI docs (development only) |
| `http://127.0.0.1:8000/api/health` | Direct backend liveness |

The local override defaults to `LLM_PROVIDER=mock`, lexical retrieval, and no
embedding calls. No AWS account or credentials are needed.

### Logs, stop, and reset

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml logs -f backend
docker compose -f docker-compose.yml -f docker-compose.local.yml logs --no-color > /tmp/skillbridge.log

# Stop containers; named volumes and data remain.
docker compose -f docker-compose.yml -f docker-compose.local.yml down
```

Do **not** run `docker compose down -v` unless you intentionally want to delete
the database and Redis volumes. There is no automatic reset.

### Development identity limitation

The application deliberately accepts `X-Development-User` only from a direct
loopback peer with no forwarding headers. A browser request through Caddy or a
published Docker port is not loopback from the backend's perspective. Therefore:

- container health checks and in-container API verification work with the
  development identity;
- the browser UI loads, but owner-scoped upload/analysis/chat calls return `403`
  unless a real OIDC provider is configured.

To exercise the full browser workflow locally, configure the Cognito or generic
OIDC values from `deploy/.env.example` in the local override environment. This
was **NOT VERIFIED** because no hosted identity provider was available. The
security behavior was intentionally not weakened to make Docker easier.

---

## 4. Configuration and secrets

| File | Purpose | Committed? |
| --- | --- | --- |
| `.env.example` | Local Compose defaults and placeholders | Yes (template only) |
| `.env` | Local values, including passwords | **No** (ignored) |
| `deploy/.env.example` | Production-like OIDC/Bedrock/Caddy values | Yes (template only) |
| `deploy/.env` | Real deployment values | **No** (ignored) |
| `backend/.env.example`, `frontend/.env.example` | Native (non-Docker) development examples | Yes |

Production-like invocation:

```bash
cp deploy/.env.example deploy/.env
# Fill in real OIDC, passwords, hostname, and region. Never commit it.
docker compose --env-file deploy/.env up -d --build
```

`docker compose --env-file deploy/.env.example config` validates without starting
anything. `docker compose config` prints resolved environment values, including
passwords, so do not paste its output into logs or reports.

No AWS key, database password, Redis password, or OIDC secret is in a Dockerfile,
image layer, example file, or committed Compose file.

### Amazon Bedrock locally

Bedrock remains optional and explicit. Missing or invalid credentials produce the
existing sanitized `502`; there is no silent mock fallback.

Option A — read-only AWS config mount (recommended):

```bash
AWS_DIR="$HOME/.aws" AWS_PROFILE=skillbridge-dev \
  docker compose -f docker-compose.yml -f docker-compose.local.yml \
    -f docker-compose.bedrock.yml up -d backend proxy
```

`AWS_DIR` is mounted at `/home/app/.aws:ro`. The container cannot modify the host
credentials. If the profile uses SSO, its cached token must be valid on the host;
refreshing SSO may require running `aws sso login` outside the container.

Option B — short-lived environment credentials:

```bash
eval "$(aws configure export-credentials --profile skillbridge-dev --format env)"
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d backend proxy
```

Shell environment values take precedence over `.env`, so the credentials are
passed only to the container process. Do not write exported credentials into
`.env`, shell history, or a report.

The application uses the standard boto3 credential chain. The minimum IAM policy
for the configured models is:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel"],
      "Resource": [
        "arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0",
        "arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.titan-embed-text-v2:0"
      ]
    }
  ]
}
```

Do not attach `bedrock:*`, `*:*`, or administrator policies. If the model is
accessed through a cross-region inference profile, scope the resource to that
inference-profile ARN instead of a wildcard. Embedding calls also need the Titan
model permission and are only used when hybrid retrieval is enabled.

---

## 5. Verification performed on 2026-12-15

| # | Check | Result |
| --- | --- | --- |
| 1 | `docker compose -f docker-compose.yml -f docker-compose.local.yml config` | **PASS** |
| 2 | `docker compose --env-file deploy/.env.example config` | **PASS** |
| 3 | AWS overlay and Bedrock overlay `config` | **PASS** (no resources started) |
| 4 | Backend image build | **PASS** |
| 5 | Frontend image build | **PASS** |
| 6 | PostgreSQL and Redis health | **PASS** (both healthy) |
| 7 | One-shot migration | **PASS** (`Exited (0)`) |
| 8 | Backend, frontend, proxy health | **PASS** (all healthy) |
| 9 | `GET /api/health` through the edge | **200** `{"status":"ok","environment":"development"}` |
| 10 | `GET /api/ready` through the edge | **200** `{"status":"ready"...}` |
| 11 | Frontend served; SPA deep link | **200**, `<title>SkillBridge AI</title>`, fallback to `index.html` |
| 12 | Edge `/api/*` reaches backend | **PASS** (health/ready responses from FastAPI) |
| 13 | PostgreSQL connectivity from backend | **PASS**; pgvector `1.0.0`, 8 public tables, Alembic `002_analysis_state` |
| 14 | Redis connectivity from backend | **PASS** (`PING` → `True`) |
| 15 | In-container API workflow | **PASS**; 1 resume + 1 job uploaded, mock analysis with 24 requirements, chat with 2 evidence items, 2 documents listed |
| 16 | Persistence after restarting `db` and `backend` | **PASS**; both document IDs still listed |
| 17 | Migration rerun | **PASS**; exit 0, `alembic current` = `002_analysis_state (head)` |
| 18 | Graceful shutdown | **PASS**; backend exit code 0, restarted healthy |
| 19 | Backend non-root | **PASS**; `uid=10001(app)` |
| 20 | Frontend non-root | **PASS**; `uid=101(nginx)` |
| 21 | Proxy non-root | **NOT APPLICABLE / NOT CLAIMED**; Caddy runs as root to bind 80/443 in the production-like edge. Local edge is loopback-only. |
| 22 | Image secret/file scan | **PASS**; no `.env`, credentials, or PEM files in `/srv`, `/opt`, or the frontend HTML root |
| 23 | Compose log scan | **PASS**; 0 matches for DB password, Redis password, AWS key patterns, or bearer tokens |
| 24 | Backend offline tests | **742 passed, 66 skipped** |
| 25 | Backend with real PostgreSQL/pgvector + Redis | **808 passed, 0 skipped** |
| 26 | Frontend lint / typecheck / tests / production build | **Passed** / **Passed** / **36/36 passed** at verification time (39 after follow-up UI tests) / build succeeded |
| 27 | Ruff / Mypy | **All checks passed** / **Success, 25 files** |
| 28 | Image size | backend **534 MB**, frontend **74.1 MB** |
| 29 | Dockerfile health check uses `/api/ready` | **PASS**; built image returns 200 readiness |
| 30 | Manual local Compose stack on isolated project name | **PASS**; all five services healthy, migrate exit 0, proxy root and deep link 200, no host ports on db/redis |

Logs: `docs/evidence/docker/` contains historical build logs, Compose startup
output, container status, and sanitized aggregate logs from the earlier pass.
The 2026-12-15 quality pass re-ran the builds, runtime smoke checks, and an
isolated local stack; the current results are rows 24–30 above. The backend image
uses `requirements.txt` only; `ruff`, `mypy`, and `pytest` are absent. The
resolved Compose configs were intentionally not stored because they contain local
passwords.

### Reproduce the verification

```bash
cp .env.example .env
docker compose -f docker-compose.yml -f docker-compose.local.yml config

docker build -t skillbridge-backend:local ./backend
docker build -t skillbridge-frontend:local ./frontend

docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.local.yml ps -a

curl -fsS http://localhost:8080/api/health
curl -fsS http://localhost:8080/api/ready
curl -fsS http://localhost:8080/ | grep '<title>SkillBridge AI</title>'

docker compose -f docker-compose.yml -f docker-compose.local.yml exec -T backend id
docker compose -f docker-compose.yml -f docker-compose.local.yml exec -T frontend id
docker compose -f docker-compose.yml -f docker-compose.local.yml run --rm migrate
docker compose -f docker-compose.yml -f docker-compose.local.yml exec -T backend alembic current

cd backend
python -m pytest -q
python -m ruff check .
python -m mypy app
```

Integration tests require the opt-in services described in the README; run them
with `POSTGRES_INTEGRATION_TEST_ENABLED=true`, a disposable PostgreSQL/pgvector
URL, and a Redis URL. They passed 808/808 in this pass.

---

## 6. AWS deployment preparation (not executed)

**Status: IMPLEMENTED AS A DESIGN AND COMMAND GUIDE; NOT VERIFIED. No AWS
infrastructure was provisioned. The existing `deploy/aws/` scripts are an
EC2/CloudFront demo and are not the target architecture below.**

### Target architecture

| Layer | AWS service | Notes |
| --- | --- | --- |
| Frontend | S3 + CloudFront | Static `dist/` from the frontend build; CloudFront OAC; SPA fallback to `index.html`; HTTPS certificate in `us-east-1` |
| API | ECR + ECS Fargate | Backend image, 2+ tasks across subnets, ALB target group on port 8000, health check `/api/ready` |
| Database | RDS PostgreSQL + pgvector | Private subnets; pgvector extension supported by the chosen engine version; automated backups and encryption |
| Cache | ElastiCache Redis | Private subnets; AUTH token and TLS (`rediss://`); used for distributed rate limits |
| AI | Amazon Bedrock | Task role permission for the exact Nova Lite and Titan model ARNs; no static keys |
| Secrets | Secrets Manager or SSM Parameter Store | Injected as ECS `secrets`, not plaintext task environment |
| Logs | CloudWatch Logs | `awslogs` driver per container; retention and alarms |
| Routing/TLS | ALB + ACM | HTTPS API origin; SPA uses an absolute `VITE_API_BASE_URL` |
| IAM | ECS task role + execution role | Task role: Bedrock and secret read. Execution role: ECR pull and log write |

Network layout: public subnets only for the ALB and NAT gateway; backend tasks,
RDS, and ElastiCache in private subnets. Security groups allow ALB → backend:8000,
backend → RDS:5432, and backend → Redis:6379. RDS and Redis have no public access.

### Image tagging and ECR

Build for the Fargate architecture and tag immutably with the Git commit:

```bash
IMAGE_TAG="$(git rev-parse --short HEAD)"
AWS_ACCOUNT_ID="<account-id>"
REGION="ap-southeast-2"
ECR_URI="$AWS_ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/skillbridge-backend"

aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$AWS_ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com"

docker buildx build --platform linux/amd64 \
  -t "$ECR_URI:$IMAGE_TAG" --push ./backend
```

Use the commit SHA (optionally `sha-<commit>-<timestamp>`), never `latest` alone.
Enable ECR image scanning and an immutable-tag policy. The frontend is built as
static assets; it is not pushed to ECR for the S3/CloudFront target. Build it with
the production API origin:

```bash
cd frontend
VITE_API_BASE_URL="https://api.example.com" npm ci && npm run build
aws s3 sync dist/ "s3://<frontend-bucket>/" --delete
aws cloudfront create-invalidation --distribution-id "<id>" --paths "/*"
```

### ECS task and service

Illustrative task definition fields (not executed):

```json
{
  "family": "skillbridge-backend",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "cpu": "1024",
  "memory": "2048",
  "executionRoleArn": "arn:aws:iam::<account>:role/skillbridge-ecs-execution",
  "taskRoleArn": "arn:aws:iam::<account>:role/skillbridge-ecs-task",
  "containerDefinitions": [{
    "name": "backend",
    "image": "<account>.dkr.ecr.ap-southeast-2.amazonaws.com/skillbridge-backend:<sha>",
    "portMappings": [{"containerPort": 8000, "protocol": "tcp"}],
    "essential": true,
    "readonlyRootFilesystem": true,
    "user": "10001:10001",
    "linuxParameters": {"initProcessEnabled": true},
    "healthCheck": {
      "command": ["CMD-SHELL", "python -c \"import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=3).status==200 else 1)\""],
      "interval": 30, "timeout": 5, "retries": 3, "startPeriod": 60
    },
    "environment": [
      {"name": "ENVIRONMENT", "value": "production"},
      {"name": "DOCUMENT_STORE", "value": "postgres"},
      {"name": "RETRIEVAL_MODE", "value": "hybrid"},
      {"name": "EMBEDDING_LIVE_EXECUTION_ENABLED", "value": "true"},
      {"name": "DEVELOPMENT_IDENTITY_ENABLED", "value": "false"},
      {"name": "AWS_REGION", "value": "ap-southeast-2"}
    ],
    "secrets": [
      {"name": "DATABASE_URL", "valueFrom": "arn:aws:secretsmanager:ap-southeast-2:<account>:secret:skillbridge/database-url"},
      {"name": "REDIS_URL", "valueFrom": "arn:aws:secretsmanager:ap-southeast-2:<account>:secret:skillbridge/redis-url"},
      {"name": "OIDC_ISSUER", "valueFrom": "arn:aws:ssm:ap-southeast-2:<account>:parameter/skillbridge/oidc-issuer"},
      {"name": "OIDC_CLIENT_ID", "valueFrom": "arn:aws:ssm:ap-southeast-2:<account>:parameter/skillbridge/oidc-client-id"},
      {"name": "OIDC_JWKS_URI", "valueFrom": "arn:aws:ssm:ap-southeast-2:<account>:parameter/skillbridge/oidc-jwks-uri"}
    ],
    "logConfiguration": {
      "logDriver": "awslogs",
      "options": {
        "awslogs-group": "/ecs/skillbridge-backend",
        "awslogs-region": "ap-southeast-2",
        "awslogs-stream-prefix": "ecs"
      }
    }
  }]
}
```

The application still validates production settings at startup and fails closed if
OIDC, HTTPS CORS, Redis, PostgreSQL, rate limits, or live provider settings are
missing. Those requirements are not relaxed in AWS.

### Safe migrations

Run exactly one migration task per release, before the service rollout:

```bash
aws ecs run-task \
  --cluster skillbridge \
  --task-definition skillbridge-migrate:<revision> \
  --launch-type FARGATE \
  --network-configuration 'awsvpcConfiguration={subnets=[<private-subnet>],securityGroups=[<backend-sg>],assignPublicIp=DISABLED}' \
  --overrides '{"containerOverrides":[{"name":"backend","command":["alembic","upgrade","head"]}]}'
```

Wait for exit code 0, then update the service. Never run migrations from every
application replica. Keep a database snapshot before destructive or long
migrations; the current migrations are additive and run in a single transaction.

### Health, logs, and rollback

- ALB target health: `/api/ready`; ECS container health uses the same endpoint.
- CloudWatch alarms: ALB 5xx/latency, ECS running-task count, RDS CPU/storage,
  Redis evictions/CPU.
- Logs are structured by the application without prompts, document text, tokens,
  or credentials. Verify redaction before enabling verbose logging.
- Rollback: redeploy the previous immutable image digest and task-definition
  revision. Do not rebuild over a tag.

```bash
aws ecs update-service --cluster skillbridge --service skillbridge-backend \
  --task-definition skillbridge-backend:<previous-revision>
```

### Illustrative cost areas

Costs are usage- and region-dependent and were **not** measured. Budget for:
Fargate vCPU/GB-hours for 2+ tasks, ALB hours and LCUs, NAT gateway hours and data
processing, RDS instance/storage/backups, ElastiCache node hours, S3 storage and
requests, CloudFront transfer/requests, CloudWatch ingestion/retention, Secrets
Manager/SSM, and Bedrock input/output tokens. A minimal two-task demo is typically
tens of dollars per month before Bedrock usage; NAT gateway and RDS often dominate.
Use the AWS Pricing Calculator and a budget alarm before provisioning.

---

## 7. Known limitations and production blockers

1. **No authenticated browser E2E in Docker.** Development identity is
   loopback-only by design; no hosted OIDC tenant was configured. The UI loads and
   unauthenticated health endpoints work, but upload/analysis/chat in the browser
   require OIDC.
2. **No AWS deployment.** ECR/ECS/RDS/ElastiCache/S3/CloudFront are documented,
   not provisioned or tested. The existing `deploy/aws/` stack is an EC2 demo, not
   this target.
3. **Local edge is HTTP and loopback-only.** The production-like Caddy path uses
   automatic TLS, but that was not exercised.
4. **Caddy runs as root** in the edge image to bind 80/443. Backend and frontend
   are non-root. A future ALB-based deployment terminates TLS outside the
   container.
5. **Backend image is 534 MB** after splitting runtime requirements
   (`requirements.txt`) from development tools (`requirements-dev.txt`). Most of
   the remaining size is runtime libraries such as PyMuPDF and the AWS SDK. A
   slimmer base or multi-stage trimming is possible but not implemented.
6. **No load, soak, concurrency, backup-restore, or failover test.** No RDS
   proxy, autoscaling policy, or multi-AZ verification.
7. **Release migration execution is documented, not automated in CI/CD.** CI
   runs `alembic upgrade head` against PostgreSQL 17 and verifies migrations, but
   a release pipeline must still run the one-off `migrate` task exactly once and
   gate on its exit status.
8. **Secrets injection is designed, not verified** against Secrets Manager or
   Parameter Store.
9. **No container image CVE scan or SBOM** is configured. CI runs `pip-audit`,
   `npm audit`, and a gitleaks secret scan; base-image scanning with a maintained
   exception policy remains follow-up.
10. **Frontend build-time configuration** means changing the API origin or OIDC
    values requires rebuilding and redeploying the SPA.

None of these limitations is hidden by a passing container start.
