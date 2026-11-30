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

The repository audit found an empty Git repository with no remote, no AWS CLI, and no Docker installation. Bedrock access therefore remains unverified; configure a provider only after validating account permissions and model access.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
uvicorn app.main:app --app-dir backend --reload
```

In another terminal:

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Copy `backend\.env.example` to `backend\.env` for configuration. The default `LLM_PROVIDER=mock` avoids paid API calls and returns baseline evidence; the Bedrock adapter is not enabled until AWS access is verified. Anthropic is not part of V1.

## API

FastAPI generates interactive documentation at `http://localhost:8000/docs`. Uploads are `POST /api/documents/resume` and `POST /api/documents/jobs`; analysis is `POST /api/analysis/{job_id}?resume_id={resume_id}` and follow-up questions use `POST /api/chat` with a required `resume_id` (and optional `job_id`) in the JSON body. Analysis and chat retrieval use only the selected resume.

## Architecture and limitations

The ingestion pipeline is upload -> validation -> extraction -> normalization -> chunking -> metadata -> scoped retrieval. The current retrieval implementation is a deterministic lexical baseline so the foundation runs without paid services or native vector dependencies.

## V1 roadmap

1. **M1 Foundation:** architecture audit, FastAPI foundation, document ingestion and validation, ownership scoping, resource safeguards, mock provider, and tests.
2. **M2 Bedrock integration:** AWS configuration, boto3 Bedrock Runtime Converse integration, structured responses, and mock/error-handling tests.
3. **M3 Resume-job intelligence:** required/preferred skill extraction, evidence classification, deterministic weighted scoring, skill gaps, and recommendations.
4. **M4 User experience:** one-resume/one-job workflow, loading/error states, and an evidence and skill-gap dashboard.
5. **M5 Quality and evaluation:** synthetic datasets, extraction/classification/evidence/score metrics, hallucination checks, latency, and cost tracking.

Embeddings, vector databases, RAG, LangChain/LangGraph, agents, and tool calling are deferred unless the M1-V1 implementation proves a concrete requirement. Persistence, authentication, and multi-resume/job tracking are future enhancements, not V1 blockers.

See [docs/architecture.md](docs/architecture.md), [docs/decisions.md](docs/decisions.md), [docs/evaluation.md](docs/evaluation.md), [docs/production-readiness.md](docs/production-readiness.md), and [docs/ai-development-workflow.md](docs/ai-development-workflow.md).
