# SkillBridge AI

SkillBridge AI is a candidate-facing Resume vs Job Description Analyzer: upload one resume and one job description, and receive an explainable match result with evidence, skill gaps, and preparation recommendations. It does not make hiring or rejection decisions.

## Current milestone

The foundation (M1) includes:

- FastAPI upload, listing, deletion, health, structured analysis, and baseline chat endpoints.
- PDF, DOCX, and TXT extraction with normalized, metadata-preserving chunks.
- A replaceable lexical retrieval store with explicit owner and resume/job document filters.
- A provider boundary with a safe local mock provider.
- A React/Vite one-resume, one-job analysis workflow.
- Focused ingestion and retrieval tests.

M2 adds an optional boto3 Bedrock Runtime Converse provider. M3.1 uses that provider for structured analysis and scores the validated result in Python. The owner previously reported a successful direct Converse call with the configuration below; that report has not been independently verified here, and full application analysis and model quality remain unverified.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
cd backend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uvicorn app.main:app --reload
```

In another terminal:

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Run the backend from `backend` so its `.env` is loaded. Environment variables override the file. `LLM_PROVIDER=mock` is the default and does not create an AWS client. The existing mock returns generic text, not analysis JSON, so the analysis endpoint returns a safe 502 in mock mode; offline analysis tests use structured test doubles. Chat remains a baseline and does not invoke the provider. Never put credentials in the example file or source. Use synthetic documents only during development; do not send real personal documents to Bedrock without explicit approval.

Open `http://localhost:5173`. The frontend uses `http://localhost:8000` by default; set `VITE_API_BASE_URL` before starting Vite to use another backend origin, for example `$env:VITE_API_BASE_URL = "http://localhost:8000"`. Vite embeds this value at build time; restart the dev server or rebuild after changing it. The frontend sends `X-Development-User: development-user` for uploads and analysis. This is a development identity, not authentication. The backend only accepts this identity mechanism when `ENVIRONMENT=development` (the default). `CORS_ORIGINS` is a comma-separated list of allowed frontend origins and defaults to `http://localhost:5173`; update it when using a different hostname or port, then restart the backend.

### Using the application

1. Select one resume and one job description in PDF, DOCX, or UTF-8 TXT format. Each file uploads immediately; wait for both to show **Uploaded and ready**. The backend default size limit is 10 MB per file, configurable with `MAX_UPLOAD_SIZE_MB`.
2. Select **Analyze**. The result shows alignment, classified requirements and resume evidence, and recommendations. Review suggestions critically; the score is not a hiring probability.
3. If an upload fails, retry it or select another file. If analysis fails, use **Retry analysis**; if the backend has restarted or a document is unavailable, upload both again. **Start a new analysis** clears the current selection; either document can also be replaced individually.

The prototype stores uploaded documents and extracted text in backend process memory, including documents replaced or cleared in the UI, until the backend restarts or the document deletion API is called. Refreshing the page loses the current selections. There is no authentication or durable storage. Successful Bedrock analysis requires configured AWS credentials, permission, model access and network connectivity, can incur charges, and sends extracted document text to AWS. See the Bedrock section below before enabling it.

### Frontend verification

From `frontend`, run `npm.cmd run build` to type-check and create a production build. For a manual check, run both servers and use synthetic text files: confirm Analyze is disabled until both uploads finish, observe upload and analysis loading states, and verify unsupported, empty, unreadable, and oversized files produce recoverable errors. With the default mock provider, analysis should show a 502 error and offer retry; it cannot show a successful result. With an approved, configured Bedrock provider and synthetic inputs, check that the score, all three assessment groups, evidence, and both recommendation sections render, then replace a document and start a new analysis. Browser network tools can confirm multipart `file` uploads, the development header, and the analysis URL with the returned IDs. Do not treat this as a live Bedrock test unless actually performed.

## Bedrock configuration and experiment

For the owner-selected configuration set `LLM_PROVIDER=bedrock`, `AWS_REGION=ap-southeast-2`, and `BEDROCK_MODEL_ID=amazon.nova-lite-v1:0`. The example file supplies the region and model but keeps mock mode enabled; both values must be nonempty for Bedrock or the backend fails at startup. Model availability, prerequisites, Marketplace/subscription requirements, quotas, and routing vary by model and account. Check [model support and regions](https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html) and your account's Bedrock access before using it.

`BEDROCK_TIMEOUT_SECONDS` (default 30) applies separately to connection and socket reads, not to the total operation; credential resolution, up to three attempts, and backoff can make the overall wait longer. `BEDROCK_MAX_OUTPUT_TOKENS` defaults to 4096 in code. `BEDROCK_TEMPERATURE` defaults to 0 and is sent to the model; set a value from 0 to 1 only when the selected model supports it. Model-specific limits may be narrower.

Boto3 uses the standard AWS credential provider chain: explicitly configured environment credentials, shared AWS credentials/configuration (including profiles), or role credentials when running on AWS, among other supported sources. It never uses credentials from application source. The chosen identity needs `bedrock:InvokeModel` on the selected model or inference profile and any required underlying resources; IAM, organization policies, model access and region availability must all permit the request. Inference profiles can route across regions and may require additional permissions: review the applicable AWS documentation and your data residency requirements.

For the `skillbridge-dev` login profile used in the owner-reported direct call, start a fresh PowerShell session at the repository root after setting up the environment above and ensuring the profile's login credentials are valid:

```powershell
.\.venv\Scripts\Activate.ps1
$env:AWS_PROFILE = "skillbridge-dev"
$env:LLM_PROVIDER = "bedrock"
$env:AWS_REGION = "ap-southeast-2"
$env:BEDROCK_MODEL_ID = "amazon.nova-lite-v1:0"
$env:BEDROCK_TIMEOUT_SECONDS = "30"
$env:BEDROCK_MAX_OUTPUT_TOKENS = "4096"
cd backend
uvicorn app.main:app --reload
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

FastAPI generates interactive documentation at `http://localhost:8000/docs`. Uploads are `POST /api/documents/resume` and `POST /api/documents/jobs`, each with one multipart `file`; they return a document including `id`, `filename`, `document_type`, `content_type`, `created_at`, and `chunks`. Analysis is `POST /api/analysis/{job_id}?resume_id={resume_id}` (no body), and follow-up questions use `POST /api/chat` with a required `resume_id` (and optional `job_id`) in the JSON body. Both selected documents must belong to the development owner and have the correct type; unknown, wrong-owner, and wrong-type IDs return 404.

Analysis returns `resume_id`, `job_id`, `alignment_score`, `requirements`, `resume_recommendations`, and `skills_to_develop`. Each requirement contains `skill`, `normalized_skill`, `importance`, `weight`, `description`, `classification`, `evidence` (verbatim resume text or null), and `explanation`. Development suggestions contain `skill`, `recommendation`, and `rationale`. Provider failures or invalid, empty, duplicate, or ungrounded output return a sanitized 502; no mock fallback or automatic model-output repair is used.

The model identifies requirements and assesses evidence; Python assigns required weight 2 and preferred weight 1, and computes `100 * sum(weight * match_value) / sum(weight)`, rounded to two decimal places. Match values are full 1, partial 0.5, missing 0. This is a resume-job alignment score, **not a probability of being hired**. Missing evidence does not mean the candidate lacks a skill. Verbatim matching validates quote presence, not whether the quote proves the classification or whether the job requirement, recommendations, or model's reasoning are correct.

## Architecture and limitations

The ingestion pipeline is upload -> validation -> extraction -> normalization -> chunking -> metadata -> scoped retrieval. The current retrieval implementation is a deterministic lexical baseline so the foundation runs without paid services or native vector dependencies.

## V1 roadmap

1. **M1 Foundation:** architecture audit, FastAPI foundation, document ingestion and validation, ownership scoping, resource safeguards, mock provider, and tests.
2. **M2 Bedrock integration:** AWS configuration, boto3 Bedrock Runtime Converse integration, and offline mock/error-handling tests. The owner reported a successful direct Converse call; application integration remains unverified live.
3. **M3 Resume-job intelligence:** structured requirements, evidence classification, deterministic weighted scoring, and recommendations; real-model evaluation remains outstanding.
4. **M4 User experience:** one-resume/one-job workflow, loading/error states, and an evidence and skill-gap dashboard; live provider validation remains outstanding.
5. **M5 Quality and evaluation:** synthetic datasets, extraction/classification/evidence/score metrics, hallucination checks, latency, and cost tracking.

Embeddings, vector databases, RAG, LangChain/LangGraph, agents, and tool calling are deferred unless the M1-V1 implementation proves a concrete requirement. Persistence, authentication, and multi-resume/job tracking are future enhancements, not V1 blockers.

See [docs/architecture.md](docs/architecture.md), [docs/decisions.md](docs/decisions.md), [docs/evaluation.md](docs/evaluation.md), [docs/production-readiness.md](docs/production-readiness.md), and [docs/ai-development-workflow.md](docs/ai-development-workflow.md).
