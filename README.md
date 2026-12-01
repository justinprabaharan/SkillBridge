# SkillBridge AI

SkillBridge AI is a candidate-facing Resume vs Job Description Analyzer: upload one resume and one job description, and receive an explainable match result with evidence, skill gaps, and preparation recommendations. It does not make hiring or rejection decisions.

## Current milestone

The foundation (M1) includes:

- FastAPI upload, listing, deletion, health, baseline analysis, and chat endpoints.
- PDF, DOCX, and TXT extraction with normalized, metadata-preserving chunks.
- A replaceable lexical retrieval store with explicit owner and resume/job document filters.
- A provider boundary with a safe local mock provider.
- A React/Vite foundation workspace.
- Focused ingestion and retrieval tests.

M2 adds an optional boto3 Bedrock Runtime Converse provider with offline tests. It has not been verified against a live AWS account. The existing analysis and chat endpoints still use their M1 baseline; uploading or analyzing documents does not invoke Bedrock.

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

Run the backend from `backend` so its `.env` is loaded. Environment variables override the file. `LLM_PROVIDER=mock` is the default and does not create an AWS client; existing endpoints return baseline evidence regardless of provider selection. Never put credentials in the example file or source. Use synthetic documents only during development; do not send real personal documents to Bedrock without explicit approval.

## Bedrock configuration and experiment

Set `LLM_PROVIDER=bedrock`, `AWS_REGION` to the intended AWS region, and `BEDROCK_MODEL_ID` to a model ID or inference profile available to your account **in that region**. Both must be nonempty or the backend fails at startup. There is deliberately no default model. Choose a model that supports Converse, system prompts, and the specified inference settings; availability, prerequisites, Marketplace/subscription requirements, quotas, and cross-region inference profile routing vary by model and account. Check [model support and regions](https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html) and your account's Bedrock access before using it.

`BEDROCK_TIMEOUT_SECONDS` (default 30) applies separately to connection and socket reads, not to the total operation; credential resolution, up to three attempts, and backoff can make the overall wait longer. `BEDROCK_MAX_OUTPUT_TOKENS` defaults to 1024. `BEDROCK_TEMPERATURE` is optional and omitted by default; set a value from 0 to 1 only when the selected model supports it. Model-specific limits may be narrower.

Boto3 uses the standard AWS credential provider chain: explicitly configured environment credentials, shared AWS credentials/configuration (including profiles), or role credentials when running on AWS, among other supported sources. It never uses credentials from application source. The chosen identity needs `bedrock:InvokeModel` on the selected model or inference profile and any required underlying resources; IAM, organization policies, model access and region availability must all permit the request. Inference profiles can route across regions and may require additional permissions: review the applicable AWS documentation and your data residency requirements.

For an **opt-in paid experiment**, first obtain approval for the AWS account, region, model, and synthetic-only input; configure the variables and credentials above. From `backend`, run:

```powershell
python -c "from app.config import get_settings; from app.providers import build_provider; r = build_provider(get_settings()).generate('Reply briefly.', 'Synthetic example: a fictional engineer knows Python.'); print(r.text)"
```

Confirm `LLM_PROVIDER=bedrock` before the experiment; otherwise this exercises the mock. The system prompt and user prompt, including any document text a future caller puts in them, are transmitted to AWS. This command uses only fictional text. Model invocation logging or other account-level logging may capture inputs and outputs if enabled; review AWS settings, data handling, and residency before any request. Do not enable SDK HTTP/debug logging for sensitive inputs or credentials. Calls can incur token-based charges and latency, including on retries; check the selected model's pricing, quotas and timeout requirements. This prototype makes no production privacy or compliance certification.

Run all backend tests without AWS access:

```powershell
cd backend
python -m pytest -q
```

The provider tests mock the client or HTTP transport, including retry behavior; they do not prove live credentials, permissions, model availability, quality, latency, or costs.

## API

FastAPI generates interactive documentation at `http://localhost:8000/docs`. Uploads are `POST /api/documents/resume` and `POST /api/documents/jobs`; analysis is `POST /api/analysis/{job_id}?resume_id={resume_id}` and follow-up questions use `POST /api/chat` with a required `resume_id` (and optional `job_id`) in the JSON body. Analysis and chat retrieval use only the selected resume.

## Architecture and limitations

The ingestion pipeline is upload -> validation -> extraction -> normalization -> chunking -> metadata -> scoped retrieval. The current retrieval implementation is a deterministic lexical baseline so the foundation runs without paid services or native vector dependencies.

## V1 roadmap

1. **M1 Foundation:** architecture audit, FastAPI foundation, document ingestion and validation, ownership scoping, resource safeguards, mock provider, and tests.
2. **M2 Bedrock integration:** AWS configuration, boto3 Bedrock Runtime Converse integration, and offline mock/error-handling tests. Live access remains unverified; structured analysis is not implemented.
3. **M3 Resume-job intelligence:** required/preferred skill extraction, evidence classification, deterministic weighted scoring, skill gaps, and recommendations.
4. **M4 User experience:** one-resume/one-job workflow, loading/error states, and an evidence and skill-gap dashboard.
5. **M5 Quality and evaluation:** synthetic datasets, extraction/classification/evidence/score metrics, hallucination checks, latency, and cost tracking.

Embeddings, vector databases, RAG, LangChain/LangGraph, agents, and tool calling are deferred unless the M1-V1 implementation proves a concrete requirement. Persistence, authentication, and multi-resume/job tracking are future enhancements, not V1 blockers.

See [docs/architecture.md](docs/architecture.md), [docs/decisions.md](docs/decisions.md), [docs/evaluation.md](docs/evaluation.md), [docs/production-readiness.md](docs/production-readiness.md), and [docs/ai-development-workflow.md](docs/ai-development-workflow.md).
