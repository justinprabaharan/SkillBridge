# SkillBridge AI

SkillBridge AI is a candidate-facing Resume vs Job Description Analyzer: upload a resume and multiple job descriptions, select a job, and request a comparison or ask follow-up questions. It does not make hiring or rejection decisions.

## Current milestone

The foundation (M1) includes:

- FastAPI upload, listing, deletion, health, structured analysis, and baseline chat endpoints.
- PDF, DOCX, and TXT extraction with structure-aware, provenance-preserving chunks.
- Deterministic BM25 lexical retrieval scoped to the selected resume and job documents.
- Source-aware retrieval completeness: question-focus classification, bounded full-document term search, per-source coverage metadata, selected-job isolation, and explicit-absence wording validation.
- A provider boundary with a safe local mock provider.
- Optional hybrid retrieval with indexing status, owner-scoped retry, and structured chat citations.
- A React/Vite workflow to reuse a resume across selected jobs and ask job-specific questions.
- Focused ingestion and retrieval tests.

M2 adds an optional boto3 Bedrock Runtime Converse provider. M3.1 uses that provider for structured analysis and scores the validated result in Python. The application has been exercised live through the real HTTP endpoints with the repository's fictional sample documents, Amazon Nova Lite generation, and Titan Text Embeddings V2 in `ap-southeast-2`: both sample-job analyses, job-requirement, candidate-experience, comparison, absence and abstention chats, and hybrid PostgreSQL/pgvector retrieval. Those runs validate integration and grounding behaviour, not general model accuracy.

## Verification status

- **Verified with live Bedrock** (fictional `demo-data` samples only): real Nova Lite analysis and chat generation, real Titan embeddings persisted in PostgreSQL/pgvector, hybrid retrieval without degradation, correct source ownership, explicit-absence wording, safe abstention, and comparison answers that no longer fail on an unrelated model-authored absence claim.
- **Verified only with deterministic tests**: citation membership and source-scope rejection, verbatim anchor rejection, malformed or non-schema output handling, absence-term coverage, related-term caution, selected-job isolation and implicit job-switch refusal, frontend/API contract checks, and degraded-retrieval metadata.
- **Verified only with deterministic tests (identity/persistence)**: OIDC/JWT verification against a local mock JWKS, claim validation, fail-closed production configuration, PostgreSQL analysis persistence and concurrent revisions, Redis sliding-window rate limiting (including multi-client and outage behaviour), and request-size/security-header handling. No hosted identity provider was used.
- **Not verified**: real-candidate or confidential documents, PDF/DOCX uploads in the live runs (live checks used the TXT samples), an actual hosted OIDC tenant, production deployment, load/quotas, regions or models other than the configuration below, and general model accuracy. The application is a controlled-pilot foundation, not a production service.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
cd backend
$env:LLM_PROVIDER = "mock"
$env:ENVIRONMENT = "development"
$env:CORS_ORIGINS = "http://127.0.0.1:5173"
python -m app.dev_server --reload
```

In another terminal:

```powershell
cd frontend
npm.cmd install
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --port 5173 --strictPort
```

Run the backend from `backend` so its `.env` is loaded. Environment variables override the file. `LLM_PROVIDER=mock` is the default and does not create an AWS client. Mock mode provides a clearly labeled literal-word comparison and generic interview guidance, **not AI analysis or question answering**; it cannot reliably assess skill gaps, experience, or suitability. Bedrock mode uses the existing provider for analysis and chat. Never put credentials in the example file or source. Use synthetic documents only during development; do not send real personal documents to Bedrock without explicit approval.

The supported assignment-demo mode is **local-only**, not a production deployment. The backend launcher binds to `127.0.0.1:8000`, disables Uvicorn proxy-header processing, and rejects host or proxy-header options. Vite dev and preview bind to `127.0.0.1` and reject host overrides that would expose them. Do not bypass these launchers or change their configuration to use LAN binding or public hosting, or expose either server through reverse proxies, tunnels, port forwarding, or published container ports.

Open `http://127.0.0.1:5173`. The commands above explicitly select mock mode and match the browser origin to CORS, even if environment settings differ. If either port is in use, do not stop another user's process; free the port with permission from the person responsible for that process or use a separately configured loopback instance. The frontend uses `http://localhost:8000` by default; set `VITE_API_BASE_URL` before starting Vite to use another local backend origin. Vite embeds this value at build time; restart the dev server or rebuild after changing it. The frontend sends `X-Development-User: development-user` on API requests. This header is spoofable and is **not authentication**. The backend accepts it only in `ENVIRONMENT=development` (the default) over loopback peer connections, and rejects known forwarding headers, including when a live provider is configured. A local proxy or tunnel that strips forwarding headers can make remote requests appear to originate from loopback; peer-address checking cannot eliminate this risk. Shared or production deployment must use the OIDC authentication described below: development identity is never accepted outside `ENVIRONMENT=development` or `test`. `CORS_ORIGINS` is a comma-separated list of allowed frontend origins and defaults to `http://localhost:5173`; update it when using a different local hostname or port, then restart the backend.

### Using the application

1. Upload a resume and two job descriptions in PDF, DOCX, or UTF-8 TXT format. Upload jobs one at a time; each remains in the list. The backend default size limit is 10 MB per file, configurable with `MAX_UPLOAD_SIZE_MB`. For synthetic examples use `demo-data\sample-resume.txt`, `demo-data\sample-job.txt`, and `demo-data\sample-job-2.txt`.
2. Select the resume and first job, then **Analyze selected job**. Select the second job and analyze again. Selecting a different document clears the previous result and answer.
3. Ask a question under the selected job, for example about experience alignment, missing skills, weaknesses, or interview preparation. After changing either selection, analyze again before asking about that pair. Delete buttons remove documents from the backend.
4. Review the result critically. In mock mode the result is only a word-overlap preview, with no score or reliable answer. In Bedrock mode the score is not a hiring probability, and generated answers and recommendations may be incorrect.

By default the prototype keeps uploaded documents, extracted text and chunks in backend process memory until the backend restarts or a document is deleted. With `DOCUMENT_STORE=postgres`, documents, analyses and document-revision counters are durable and shared across workers. Refreshing the page reloads the document list but loses the selections and displayed analysis. Development mode accepts the spoofable loopback `X-Development-User` header; every other environment requires a verified OIDC bearer token (see Authentication below). Bedrock analysis and chat require configured AWS credentials, permission, model access and network connectivity, can incur charges, and send extracted document text or retrieved excerpts to AWS. See the Bedrock section below before enabling it.

### PostgreSQL document storage (optional)

Set `DOCUMENT_STORE=postgres` and configure `DATABASE_URL` to store documents and chunks in PostgreSQL. PostgreSQL mode fails if the URL is missing or migrations have not been applied. Apply migrations first with `cd backend` then `alembic upgrade head`. Integration tests require an explicit URL for `127.0.0.1:5434/skillbridge_test` or `127.0.0.1:5435/skillbridge_rag_test` and verify the database identity before migration. The disposable PostgreSQL test container uses tmpfs, so its data is not persistent across restarts; the controlled-pilot deployment stack mounts a named volume for durable database storage. Chat retrieval is BM25 lexical ranking by default, scoped to the owner and the document's current version. Set `RETRIEVAL_MODE=hybrid` to also use pgvector similarity search; see [docs/rag.md](docs/rag.md). Analyses and document-revision counters are stored in PostgreSQL (`analyses`, `document_revisions`, migration `002_analysis_state`), so they survive restarts and are shared by multiple workers. The default is `DOCUMENT_STORE=memory`.

### Frontend verification

From `frontend`, run `npm.cmd test` to check the local-only server configuration plus the OIDC authorization-code, PKCE, state, nonce, callback, and logout behaviour, and `npm.cmd run build` to type-check and create a build; when OIDC variables are unset, the frontend keeps the loopback development identity, and when they are set it shows the OIDC sign-in gate; the build is not approval for production deployment. With mock mode, use the three synthetic example files to check that both jobs remain selectable, each preview displays its own job, and chat clearly labels its limitations. Unsupported and invalid files should show errors. Only with separately approved, configured Bedrock access and synthetic inputs, verify generated analyses and answers against both documents. Mock verification does not establish model quality or live Bedrock access.

## Authentication

Every API route requires authentication. The owner identity is always derived from a verified token; request headers are never trusted outside development.

- **Development/test**: `DEVELOPMENT_IDENTITY_ENABLED=true` (default) and `ENVIRONMENT=development` accept the spoofable `X-Development-User` header only over a direct loopback connection. Forwarding headers are rejected.
- **Amazon Cognito (recommended hosted provider)**: set `OIDC_PROVIDER=cognito`, `OIDC_ISSUER` to the User Pool issuer (for example `https://cognito-idp.ap-southeast-2.amazonaws.com/ap-southeast-2_jlPxH5RSq`), `OIDC_CLIENT_ID` to the public SPA app client ID, and `OIDC_JWKS_URI` to `<issuer>/.well-known/jwks.json`. Cognito access tokens are verified against the JWKS with signature, `iss`, `exp`, `nbf`, `iat`, `token_use=access`, `client_id`, and `sub` checks. ID tokens are rejected as API bearer tokens. `OIDC_AUDIENCE` is not used in this mode and is never reinterpreted as a client ID.
- **Generic OIDC**: set `OIDC_PROVIDER=generic` (or leave `auto` with a non-Cognito issuer), `OIDC_ISSUER`, `OIDC_AUDIENCE`, and `OIDC_JWKS_URI` (HTTPS in production). Tokens are verified against the issuer's JWKS with signature, `iss`, `aud`, `exp`, `nbf`, `iat`, and permitted-algorithm checks. Signing keys are cached with a TTL and refreshed on key rotation. Missing configuration fails closed.
- **Any other environment**: send `Authorization: Bearer <access token>`.

No password or token-issuing system is included. The frontend performs the Authorization Code + PKCE (S256) flow when `VITE_OIDC_ISSUER` and `VITE_OIDC_CLIENT_ID` are set. It generates and validates a cryptographically random `state`, PKCE verifier, and OIDC `nonce`, loads the provider discovery document, checks that the discovered issuer and endpoint relationships match the configured issuer, and validates the ID-token nonce before storing the session. Optional variables are `VITE_OIDC_REDIRECT_URI`, `VITE_OIDC_SCOPE`, `VITE_OIDC_AUDIENCE` (generic only), `VITE_OIDC_PROVIDER`, `VITE_COGNITO_DOMAIN`, `VITE_OIDC_LOGOUT_REDIRECT_URI`, and `VITE_OIDC_GOOGLE_IDP`.

Cognito sign-in supports both the normal hosted-login action (email/password or any pool IdP) and a distinct Google action that adds `identity_provider=Google` to the same validated callback and PKCE flow. Cognito sign-out uses the managed login domain with `client_id` and `logout_uri`; generic OIDC keeps `id_token_hint` and `post_logout_redirect_uri`. Tokens and temporary authentication state are held in `sessionStorage` and cleared on sign-out or a 401 response. The nginx image sends a strict Content Security Policy plus HSTS, `X-Content-Type-Options`, `Referrer-Policy`, frame protection and `Permissions-Policy`; the policy allows same-origin scripts, styles, fonts and API calls plus the configured API, OIDC issuer and managed-login origins, and Cognito/Google sign-in still works because it is a top-level redirect rather than a framed or embedded resource. No client secret is configured or stored in the frontend.

`ENVIRONMENT=production` validates configuration at startup and refuses to start unless a live provider, PostgreSQL, Redis, an explicit HTTPS CORS allowlist, positive rate limits, and disabled development identity are configured. Stack traces and document contents are never returned to clients; bearer tokens and JWTs are redacted from logs.

## Distributed rate limiting

Expensive routes are limited per authenticated user and per client IP for unauthenticated requests. Set `RATE_LIMIT_UPLOAD_PER_MINUTE`, `RATE_LIMIT_ANALYSIS_PER_MINUTE`, `RATE_LIMIT_CHAT_PER_MINUTE`, and `RATE_LIMIT_ANONYMOUS_PER_MINUTE` (falling back to `RATE_LIMIT_PER_MINUTE`). With `REDIS_URL` set, limits use an atomic Redis sliding window and return `429` with `Retry-After`. Redis errors fail closed with `503` rather than allowing unlimited traffic. Without Redis, development uses a single-process limiter; production refuses to start without Redis.

## Controlled-pilot Docker deployment

The repository includes a deployment stack with FastAPI, PostgreSQL/pgvector, Redis, the built frontend served by nginx, and Caddy for TLS termination:

```bash
cp deploy/.env.example deploy/.env   # fill in secrets and OIDC values
 docker compose --env-file deploy/.env up -d --build
```

Migrations run in a dedicated one-shot `migrate` service (and are never executed during API startup). The API container runs as a non-root user with a read-only root filesystem, health checks, and resource limits. See `docker-compose.yml`, `deploy/Caddyfile`, and `deploy/.env.example`.

Pilot checklist:

1. Register a public SPA client with the OIDC provider (no client secret). Use the site root as both the callback and sign-out URI (for example `https://skillbridge.example.com/`), enable Authorization Code with PKCE (S256), and include the `openid email profile` scopes. For Cognito, also enable the Google identity provider if the Google action should be shown. For generic OIDC, make the API audience match `OIDC_AUDIENCE`; Cognito instead validates `OIDC_CLIENT_ID` against the access token's `client_id` claim.
2. Copy `deploy/.env.example` to `deploy/.env`, replace every placeholder, and keep the file out of version control. `POSTGRES_PASSWORD` and `REDIS_PASSWORD` are required by Compose; no credentials are embedded in the images.
3. Run `docker compose --env-file deploy/.env up -d --build`. The `migrate`, `db`, and `redis` health/readiness conditions gate the backend, so the API does not start against an unmigrated or unavailable database.
4. Confirm `docker compose --env-file deploy/.env ps` shows healthy services, then check `https://<site>/api/health` (liveness) and `https://<site>/api/ready` (database plus Redis readiness).
5. For a later upgrade, run `docker compose --env-file deploy/.env run --rm migrate` before restarting the backend. Roll back with `alembic downgrade -1` in a maintenance window, after taking a database backup.
6. Keep `DOCKER_SUBNET` and `TRUSTED_PROXY_IPS` aligned. Caddy is the only service that publishes ports; PostgreSQL, Redis, the API, and the frontend stay on the private network. The API does not use Uvicorn proxy-header rewriting, so client addresses are resolved only from `TRUSTED_PROXY_IPS`.

## AWS public demo deployment

`deploy/aws/` provisions an AWS-hosted demo of this same Compose stack. It is not a production-scale design: one EC2 instance runs the containers, encrypted EBS holds PostgreSQL and Redis, Systems Manager provides shell access (no SSH, no IAM users, no static keys), Parameter Store holds every runtime setting, CloudWatch receives container logs, and CloudFront provides HTTPS on an AWS-generated hostname. There is no custom domain.

Single origin: CloudFront forwards `/api/*` to the API and everything else to nginx, so the SPA uses same-origin `/api` requests. API responses and uploads are never cached; hashed `/assets/*` are immutable and the shell is revalidated. CloudFront sends `X-Origin-Verify` to the origin, Caddy rejects requests without it, and the security group only admits CloudFront's origin-facing prefix list. The instance role is limited to Systems Manager management, the `/skillbridge/demo` parameters, the deployment artifact bucket, the log group, and the two configured Bedrock models.

```bash
# 1. Read-only eligibility and cost check (creates nothing)
AWS_PROFILE=skillbridge-dev bash deploy/aws/preflight.sh

# 2. After explicit approval: create parameters and the stack
AWS_PROFILE=skillbridge-dev bash deploy/aws/provision.sh

# 3. Register the printed https://<distribution>.cloudfront.net/ as the Cognito
#    callback and sign-out URL (manual, only after authorization), then:
AWS_PROFILE=skillbridge-dev bash deploy/aws/deploy.sh

# Status, rollback, and cost shutdown
AWS_PROFILE=skillbridge-dev bash deploy/aws/status.sh
AWS_PROFILE=skillbridge-dev bash deploy/aws/rollback.sh
CONFIRM=yes AWS_PROFILE=skillbridge-dev bash deploy/aws/cleanup.sh
```

Deployment details:

- `provision.sh` resolves the current Ubuntu 24.04 AMI, default VPC subnet and CloudFront prefix list, generates URL-safe PostgreSQL/Redis passwords and the origin secret, and stores them as `SecureString` parameters under `/skillbridge/demo`. Nothing secret is written to the repository or the CloudFormation template; secret parameter values are never printed.
- `deploy.sh` packages the repository (excluding `.git`, `node_modules`, build output and every `.env`), uploads it to the stack's private S3 bucket, and runs the deployment through Systems Manager. The instance renders `/opt/skillbridge/.env` from Parameter Store, builds the images, runs `alembic upgrade head` in the one-shot `migrate` service, then starts the stack and waits for `/api/ready` through Caddy.
- CloudFront terminates TLS, so `deploy/Caddyfile.cloudfront` disables automatic HTTPS and listens on port 80 only. The origin rewrites `X-Forwarded-For` from CloudFront's `CloudFront-Viewer-Address`, which viewers cannot forge, so per-IP rate limiting sees the real address. The API tolerates the `address:port` form of that header.
- Bedrock uses the instance role through the normal SDK credential chain. The Compose file's empty `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`AWS_SESSION_TOKEN` values are ignored by the SDK, so no static key is needed on the instance.
- Logs are in `/skillbridge/demo` (`aws logs tail /skillbridge/demo --since 30m --follow`). CloudFront needs no log bucket for the demo.
- The model IDs stay `amazon.nova-lite-v1:0` and `amazon.titan-embed-text-v2:0`. Do not switch to a cross-region inference profile: the Free plan does not support cross-Region features.

Cost and eligibility: at the published ap-southeast-2 list prices the running stack costs about **$47.69/month** (EC2 t3.medium $38.54, 50 GiB gp3 $4.80, public IPv4 $3.65, plus under $1 of logs/S3); CloudFront's 1 TB and 10M requests/month free tier covers demo traffic, and Bedrock is usage-priced (Nova Lite $0.000063/1K input and $0.000252/1K output tokens). The current account is on the AWS Free plan with credits covering these charges; EC2, EBS, CloudFront, Systems Manager, CloudWatch, S3, Cognito, Bedrock and CloudFormation are all on the Free plan's supported-service list, so no plan upgrade is required. The Free plan expires 2027-05-11. `cleanup.sh` deletes the stack, including the database volume.

## Bedrock configuration and experiment

For the documented configuration set `LLM_PROVIDER=bedrock`, `AWS_REGION=ap-southeast-2`, and `BEDROCK_MODEL_ID=amazon.nova-lite-v1:0`. The example file supplies the region and model but keeps mock mode enabled; both values must be nonempty for Bedrock or the backend fails at startup. Model availability, prerequisites, Marketplace/subscription requirements, quotas, and routing vary by model and account. Check [model support and regions](https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html) and your account's Bedrock access before using it.

`BEDROCK_TIMEOUT_SECONDS` (default 30) applies separately to connection and socket reads, not to the total operation. Bedrock inference uses exactly one SDK attempt; automatic retries are disabled. `BEDROCK_MAX_OUTPUT_TOKENS` defaults to 4096 in code. AWS currently lists a 10,000-token output maximum for Nova Lite. `BEDROCK_TEMPERATURE` defaults to 0 and is sent to the model; set a value from 0 to 1 only when the selected model supports it.

Copying `backend/.env.example` explicitly sets `BEDROCK_MAX_OUTPUT_TOKENS=1024` for the documented pilot, overriding the 4096 code default. Do not increase the pilot limit for a live request without separate approval.

### Temporary one-attempt session

Only after separate authorization, start a fresh PowerShell session at the repository root and enter the approved region and model when prompted. These variables affect only this process and its children; they do not configure credentials or modify AWS files. Use an already authorized credential source; do not enter credentials here.

```powershell
.\.venv\Scripts\Activate.ps1
$env:LLM_PROVIDER = "bedrock"
$env:AWS_REGION = Read-Host "Approved AWS region"
$env:BEDROCK_MODEL_ID = Read-Host "Approved Bedrock model ID"
Set-Location backend
python -c "from app.config import get_settings; from app.providers import BedrockProvider, build_provider; p = build_provider(get_settings()); assert isinstance(p, BedrockProvider) and p.max_attempts == 1, 'One-attempt Bedrock configuration required'; print('Bedrock SDK total attempts:', p.max_attempts)"
```

The verification constructs no SDK client, resolves no credentials, and makes no AWS call. Stop if it fails. In the same session, start the backend with `python -m app.dev_server` only when authorized. Each analysis or chat submission is a separate inference request: the limit is **one SDK attempt per submission**, not a session-wide request cap. The application does not retry or fall back automatically; stop after a failure rather than resubmitting unless separately authorized. Close the shell to discard the temporary environment.

For structured analysis, 4096 output tokens is a reasonable starting budget rather than the 2048-token limit that produced the recorded `max_tokens` stop. AWS currently lists Nova Lite's maximum as 10,000 output tokens, so 4096 is supported. Each requirement needs several fields and usually an evidence reference, and the schema does not cap the number of requirements or suggestions; no fixed budget guarantees completion. At the published Sydney standard output rate of $0.252 per million tokens, the maximum incremental output charge from raising a 2,048-token cap to 4,096 is about $0.00052 per call, or $0.00155 over three calls if all additional tokens are generated. Actual charges depend on tokens used, not the configured cap. Larger budgets require separate approval before any live request or change to the separately approved 1,024-token pilot setting. Token-limit and other incomplete responses fail with a sanitized 502, never a partial analysis.

Boto3 uses the standard AWS credential provider chain: explicitly configured environment credentials, shared AWS credentials/configuration (including profiles), or role credentials when running on AWS, among other supported sources. It never uses credentials from application source. The chosen identity needs `bedrock:InvokeModel` on the selected model or inference profile and any required underlying resources; IAM, organization policies, model access and region availability must all permit the request. Inference profiles can route across regions and may require additional permissions: review the applicable AWS documentation and your data residency requirements.

For the `skillbridge-dev` login profile used for the reported direct call, start a fresh PowerShell session at the repository root after setting up the environment above and ensuring the profile's login credentials are valid:

```powershell
.\.venv\Scripts\Activate.ps1
$env:AWS_PROFILE = "skillbridge-dev"
$env:LLM_PROVIDER = "bedrock"
$env:AWS_REGION = "ap-southeast-2"
$env:BEDROCK_MODEL_ID = "amazon.nova-lite-v1:0"
$env:BEDROCK_TIMEOUT_SECONDS = "30"
$env:BEDROCK_MAX_OUTPUT_TOKENS = "4096"
cd backend
python -m app.dev_server --reload
```

These process environment variables override `.env`. Other AWS credential environment variables can take precedence over the profile; remove conflicting credentials from the session without writing secrets to project files. Use `LLM_PROVIDER=mock` for offline operation. AWS login profiles require AWS CRT; the Boto3 and AWS CRT versions reported for the direct call are pinned in `backend\requirements.txt`.

For an **opt-in paid experiment**, first obtain approval for the AWS account, region, model, and synthetic-only input; configure the variables and credentials above. From `backend`, run:

```powershell
python -c "from app.config import get_settings; from app.providers import build_provider; r = build_provider(get_settings()).generate('Reply briefly.', 'Synthetic example: a fictional engineer knows Python.'); print(r.text)"
```

Confirm `LLM_PROVIDER=bedrock` before the experiment; otherwise this exercises the mock. Analysis transmits the selected documents' extracted text to AWS. This command uses only fictional text. Model invocation logging or other account-level logging may capture inputs and outputs if enabled; review AWS settings, data handling, and residency before any request. Do not enable SDK HTTP/debug logging for sensitive inputs or credentials. Calls can incur token-based charges and latency, including on retries; check the selected model's pricing, quotas and timeout requirements. This prototype makes no production privacy or compliance certification.

Run all backend tests without AWS access:

```powershell
cd backend
python -m pytest -q
```

The provider tests mock the client or HTTP transport, including retry behavior; they do not prove live credentials, permissions, model availability, quality, latency, or costs.

## API

FastAPI generates interactive documentation at `http://localhost:8000/docs`. Uploads are `POST /api/documents/resume` and `POST /api/documents/jobs`, each with one multipart `file`; they return a document including `id`, `filename`, `document_type`, `content_type`, `created_at`, `chunks`, and `indexing`. `GET /api/documents/{id}/indexing` checks indexing state; `POST /api/documents/{id}/indexing/retry` retries embedding for that owner's document. Analysis is `POST /api/analysis/{job_id}?resume_id={resume_id}` (no body), and follow-up questions use `POST /api/chat` with required `resume_id`, `job_id`, `question`, and the complete returned `analysis` in the JSON body. Both selected documents must belong to the development identity and have the correct type; unknown, wrong-identity, and wrong-type IDs return 404. Missing analysis returns 422; stale, altered, or mismatched analysis returns 409 and requires reanalysis.

Analysis returns `resume_id`, `job_id`, `mode`, `alignment_score`, `requirements`, `resume_recommendations`, and `skills_to_develop`. In mock mode, `alignment_score` is null, entries are literal line/word comparisons rather than validated requirements, and `partial`/`missing` mean only that a shared word was found or not found. In AI mode, each requirement contains `skill`, `normalized_skill`, `importance`, `weight`, `description`, `classification`, `evidence` (verbatim resume text or null), and `explanation`. Development suggestions contain `skill`, `recommendation`, and `rationale`. Provider failures or invalid, empty, duplicate, or ungrounded analysis output return a sanitized 502; there is no automatic mock fallback.

Chat checks the submitted analysis against the latest result for the selected document pair. By default it uses deterministic BM25 lexical ranking on existing page-aware chunks (at most 900 characters each), restricted to those two documents, and sends up to three excerpts per document (at most 5,400 excerpt characters total), plus a question capped at 2,000 characters and reference metadata. With `RETRIEVAL_MODE=hybrid`, lexical results are always eligible and strong vector-only results (cosine distance below the calibrated 0.75 ceiling) can also become evidence; chat abstains when the final evidence is uncertain, and the response adds `relevance_status` to retrieval metadata. A failed query embedding returns 503 and does not fall back to BM25.

On top of retrieval, `backend/app/completeness.py` classifies the question and adds bounded, deterministic coverage evidence. Job-requirement questions search only the selected job; candidate questions search only the resume; comparison questions attribute each side to its own document. The prompt receives server-computed `source_search` coverage (found, missing, related terms) for complete selected documents, never the complete documents themselves. An absence claim (`not_listed`) is accepted only when the server searched the selected job for that term, the term is genuinely absent from the complete job document, it was an explicitly requested job-side term, and the wording says "not explicitly listed" rather than "not required". Prose absence and definitive-absence wording in job claims are rejected. For comparisons, unrequested or provably false absence claims are discarded before the answer is returned, while every surfaced claim still passes citation, source-scope, anchor and absence checks. Chat output must match a structured schema; membership validation does not prove semantic entailment. See [docs/rag.md](docs/rag.md). This excerpt cap applies only to chat. Structured analysis sends the full selected resume and job text, plus the resume's chunk-addressed evidence representation and schema; there is no separate prompt-token preflight, and extracted text is limited to 1,000,000 characters per document by default (`MAX_EXTRACTED_TEXT_CHARS`). Model context limits may still reject a large analysis. The prompt distinguishes job requirements from resume evidence, labels uploaded text as untrusted data, and instructs the model not to invent years of experience. Lexical retrieval can miss synonyms and can match text that does not answer the question. Mock chat remains a labeled non-AI preview and does not reliably answer questions.

Run `python -m scripts.evaluate_chat` from `backend` for five offline synthetic contract cases. All five currently pass; this checks schema, source-ID validation, abstention, and prompt framing against fixed outputs, not live model quality.

| Synthetic chat case | Expected behavior | Result |
| --- | --- | --- |
| Supported claim | Accept a claim with a retrieved source ID | Pass |
| Empty evidence | Abstain without claims or citations | Pass |
| Unknown source | Reject a citation not in retrieved evidence | Pass |
| Malformed output | Reject extra schema fields | Pass |
| Injected passage | Keep passage framed as untrusted data | Pass |

The model identifies requirements and assesses evidence; Python assigns required weight 2 and preferred weight 1, and computes `100 * sum(weight * match_value) / sum(weight)`, rounded to two decimal places. Match values are full 1, partial 0.5, missing 0. This is a resume-job alignment score, **not a probability of being hired**. Missing evidence does not mean the candidate lacks a skill. Recognized skills-list and personal-project evidence is treated as partial, with a matching explanation, rather than proof of professional work. Verbatim matching and these heuristics cannot reliably recognize every resume layout or verify job requirements, recommendations, or model reasoning; human review remains necessary.

## Architecture and limitations

The ingestion pipeline validates uploads, extracts ordered document blocks, normalizes text, and chunks within page and section boundaries. PDF text blocks use PyMuPDF reading order; headings are inferred from recognized labels, typography, and conservative text patterns. Recognized headings stay with the following content as chunk context. DOCX body paragraphs and tables are traversed in order, including nested tables within cells; headers, footers, and other package parts are not extracted. DOCX table rows include first-row header labels when available; the first row is treated as the header. TXT input remains strict UTF-8 with paragraph, heading, and list candidates. PDF layout and table reconstruction are best-effort; OCR and arbitrary PDF table reconstruction are not supported.

Chunking defaults to a 450 estimated-token target, 60 estimated-token overlap, a 600 estimated-token maximum, an 80-token minimum, and a 900-character hard limit. Values can be set with `CHUNK_TARGET_SIZE`, `CHUNK_OVERLAP`, `CHUNK_MAX_SIZE`, `CHUNK_MIN_SIZE`, `CHUNK_MAX_CHARACTERS`, and `CHUNKER_VERSION`; invalid combinations fail settings validation. Splits prefer paragraph, sentence, line, and word boundaries, then fall back to bounded character splits. Text overlap aims for the configured estimate and snaps to a nearby word boundary only when the extra overlap stays within roughly twice that estimate. It does not cross sections or pages. Table rows and structured records do not overlap; oversized rows are split and retain table/header provenance.

Token counts use the named `unicode_word_piece_estimate_v1` local heuristic and may underestimate provider token counts. The estimate is used for chunk sizing only; actual provider token usage can differ. It is not a provider tokenizer. Chunk metadata includes sequence, version, counting strategy, estimate, section, page, block type, explicitly named source offsets, and table provenance where available. Chunk IDs remain deterministic sequence IDs scoped by document; the version field distinguishes chunk sets made with different chunking behavior. Evidence offsets remain chunk-local. Source offsets refer to normalized extracted page text for PDFs and to the normalized document text stream for TXT and DOCX.

BM25 is the default because retrieval is limited to the selected documents and deterministic lexical ranking needs neither an embedding model nor a vector service. Lexical retrieval can miss synonyms, so an optional hybrid mode adds pgvector similarity search over Titan embeddings stored in PostgreSQL; this path has been exercised live with Titan Text Embeddings V2 and the sample documents. The deterministic completeness search remains the authority for absence: a top-k or vector miss never proves a term is absent from the selected document. See [docs/rag.md](docs/rag.md).

## V1 roadmap

1. **M1 Foundation:** architecture audit, FastAPI foundation, document ingestion and validation, ownership scoping, resource safeguards, mock provider, and tests.
2. **M2 Bedrock integration:** AWS configuration, boto3 Bedrock Runtime Converse integration, and offline mock/error-handling tests. A direct Converse call has been reported; application integration remains unverified live.
3. **M3 Resume-job intelligence:** structured requirements, evidence classification, deterministic weighted scoring, and recommendations; real-model evaluation remains outstanding.
4. **M4 User experience:** one-resume/multi-job workflow, loading/error states, and an evidence and skill-gap dashboard; live provider validation remains outstanding.
5. **M5 Quality and evaluation:** synthetic datasets, extraction/classification/evidence/score metrics, hallucination checks, latency, and cost tracking.

Agents, LangChain/LangGraph and tool calling remain deferred. Hybrid retrieval with pgvector is optional and described in [docs/rag.md](docs/rag.md). Document storage is process-local unless `DOCUMENT_STORE=postgres` is set; authentication is the OIDC/JWT bearer-token model described above.

Synthetic evaluation datasets and deterministic offline score-arithmetic checks exist, but they do not establish model accuracy. Live model-quality evaluation remains unverified. See the [evaluation documentation](docs/evaluation.md).
