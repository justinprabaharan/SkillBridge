# SkillBridge AI

SkillBridge AI is a candidate-facing career intelligence assistant: upload a resume and job descriptions, retrieve supporting evidence, and identify areas to prepare. It does not make hiring or rejection decisions.

## Current milestone

The foundation includes:

- FastAPI upload, listing, deletion, health, baseline analysis, and chat endpoints.
- PDF, DOCX, and TXT extraction with normalized, metadata-preserving chunks.
- A replaceable retrieval store with explicit resume/job document filters.
- A provider boundary with a safe local mock provider.
- A responsive React/Vite upload workspace.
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

Copy `backend\.env.example` to `backend\.env` for configuration. The default `LLM_PROVIDER=mock` avoids paid API calls and returns baseline evidence; Bedrock and Anthropic adapters are intentionally not enabled until access is verified.

## API

FastAPI generates interactive documentation at `http://localhost:8000/docs`. Uploads are `POST /api/documents/resume` and `POST /api/documents/jobs`; analysis is `POST /api/analysis/{job_id}` and follow-up questions use `POST /api/chat`.

## Architecture and limitations

The ingestion pipeline is upload -> validation -> extraction -> normalization -> chunking -> metadata -> retrieval -> evidence. The current retrieval implementation is a deterministic lexical baseline so the foundation runs without paid services or native vector dependencies. The next milestone should add a tested embedding/vector adapter (FAISS where supported), provider adapters using Bedrock Converse and explicit Anthropic configuration, durable ownership-scoped storage, authentication, and structured LLM output validation.

See [docs/architecture.md](docs/architecture.md), [docs/decisions.md](docs/decisions.md), [docs/evaluation.md](docs/evaluation.md), [docs/production-readiness.md](docs/production-readiness.md), and [docs/ai-development-workflow.md](docs/ai-development-workflow.md).
