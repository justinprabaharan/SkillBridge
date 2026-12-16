# SkillBridge AI

SkillBridge AI is a candidate-facing resume-to-job analysis assistant. Upload one resume and one or more job descriptions, select a pair, and get a structured comparison: which job requirements are supported by resume evidence, which are only partially supported, which have no supporting evidence, a transparent alignment score, and follow-up answers grounded in the selected documents. You can also ask follow-up questions about another retained job by its displayed label, for example: **"How does my experience align with Job #2?"**

It is deliberately **not** a hiring or rejection tool. The alignment score is a descriptive resume-to-job percentage, not a probability of being hired. Missing evidence does not prove a candidate lacks a skill. All output requires human review.

## What it does

- **Evidence-backed analysis.** The model returns structured requirement assessments; Python validates the schema, resolves every cited quote and offset against the selected resume chunks, and computes the score deterministically. Required requirements weigh `2`, preferred `1`; full match is `1`, partial `0.5`, missing `0`.
- **Grounded follow-up chat.** Answers must cite retrieved chunks from the selected resume/job and include a verbatim anchor in the cited chunk. Missing or weak evidence produces an explicit abstention. Citation checks prove membership/scope/anchor, not semantic entailment.
- **Explicit cross-job chat.** Jobs are displayed as `Job #1`, `Job #2`, ... in owner-scoped catalog order. Naming a displayed label resolves to that job's stored analysis for the same resume and owner, validates document/analysis versions, and returns actionable guidance if the job was not analyzed or the reference is ambiguous/unavailable. It never switches documents implicitly or crosses owner boundaries.
- **Mock mode is not AI.** The default local provider performs a deterministic literal text-comparison preview with no numeric score and clearly labelled illustrative chat.

Committed demo inputs live in `demo-data/` and are synthetic.

## Reviewer quick start

Prerequisites: Python 3.13, Node.js 22+/npm, and PowerShell (macOS/Linux equivalents are in the repo docs). No AWS account, PostgreSQL, or Redis is needed for the default mock/lexical/in-memory mode.

```powershell
# Terminal 1: backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
cd backend
$env:LLM_PROVIDER = "mock"
$env:ENVIRONMENT = "development"
$env:CORS_ORIGINS = "http://127.0.0.1:5173"
python -m app.dev_server --reload
```

```powershell
# Terminal 2: frontend
cd frontend
npm.cmd install
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd run dev -- --port 5173 --strictPort
```

Open `http://127.0.0.1:5173`, then:

1. Upload `demo-data/sample-resume.txt` as the resume.
2. Upload `demo-data/sample-job.txt`, then `demo-data/sample-job-2.txt`, one at a time. They appear as `Job #1` and `Job #2`.
3. Select the resume and `Job #1`, then click **Analyze selected job**.
4. Select `Job #2` and analyze it (or ask directly after analyzing it), then try: **"How does my experience align with Job #2?"**
5. Try a normal question against the selected job. The UI shows the selected context, any referenced-job notice, stale-analysis guidance, and answer citations in AI/hybrid mode.
6. Delete a document through the confirmation dialog to see affected selections/results/chat clear.

Docker Compose files exist for a local stack and a production-like stack, but `X-Development-User` is accepted only from a direct loopback peer. Through the Caddy browser path, use OIDC or expect `403` on owner-scoped calls; this fail-closed behavior was not weakened for Docker. See [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md).

### Recorded live demo (historical evidence)

The default Docker path runs the mock provider, and the bounded Docker development-identity path cannot safely use `X-Development-User` through Caddy because the browser request does not come from a direct loopback peer. That restriction is intentional and was not weakened for review. To see the real Amazon Bedrock flow, use the optional read-only Bedrock overlay with your own AWS profile and OIDC configuration as described in [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md).

A recorded browser demonstration of the real live path is kept in [docs/evidence/live-demo/](docs/evidence/live-demo/README.md): screenshots, logs, and the synthetic-data transcript captured on 2026-12-14 with live Amazon Bedrock analysis and embeddings on the non-Docker development setup. This is historical evidence of the real flow, not a mock run and not re-run for this submission.

### Validation

Run backend commands from `backend` and frontend commands from `frontend`:

```powershell
# Backend
..\.venv\Scripts\python.exe -m pytest -q
..\.venv\Scripts\python.exe -m ruff check .
..\.venv\Scripts\python.exe -m mypy app
..\.venv\Scripts\python.exe -m scripts.evaluate_offline
..\.venv\Scripts\python.exe -m scripts.evaluate_benchmark
..\.venv\Scripts\python.exe -m scripts.evaluate_benchmark --mode fake
..\.venv\Scripts\python.exe -m scripts.evaluate_retrieval
..\.venv\Scripts\python.exe -m scripts.evaluate_chat

# Frontend
npm.cmd run lint
npm.cmd run typecheck
npm.cmd test
npm.cmd run build
```

Offline checks exercise fixed fixtures and make no Bedrock/Titan calls. Optional live Bedrock and PostgreSQL/pgvector/Redis configuration is documented in [docs/rag.md](docs/rag.md) and [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md); live provider calls transmit document text to AWS and can incur charges. Historical synthetic live-pilot evidence is retained under `docs/evidence/` and summarized in [docs/evaluation.md](docs/evaluation.md); it was not re-run for this submission.

## Engineering decisions

- **Stack:** React 19 + TypeScript + Vite frontend; Python 3.13 + FastAPI + Pydantic v2 backend; PostgreSQL 17 with `pgvector` for durable document/analysis/embedding storage; Redis for production distributed rate limiting. In-memory catalog/state is the local default, so state is process-local and lost on restart.
- **Providers:** `LLMProvider` and `EmbeddingProvider` protocols isolate the SDK. Documented AI configuration uses `amazon.nova-lite-v1:0` (Amazon Nova Lite) for structured analysis and chat and `amazon.titan-embed-text-v2:0` (Titan Text Embeddings V2, 1024 dimensions) for optional embeddings in `ap-southeast-2`. Provider failures return sanitized errors with no mock fallback. The provider is built during application lifespan and stored in `app.state.provider`. `get_provider(request)` retrieves it from `request.app.state.provider` through dependency injection, and tests substitute providers through app state.
- **Retrieval:** BM25 lexical retrieval is the deterministic default. Optional hybrid retrieval combines lexical and pgvector candidates with Reciprocal Rank Fusion (`1 / (60 + rank)`) rather than a learned reranker. Vector-only candidates must pass a calibrated cosine-distance ceiling (`0.75`); hybrid query-embedding failure fails closed (`503`) instead of silently degrading. There is no ANN index yet; exact pgvector scans are used.
- **Structured generation and grounding:** prompts live in one versioned module (`skillbridge-analysis-v2`, `skillbridge-grounding-v8`). Documents/questions/excerpts are labelled untrusted data; prompt injection is treated as an input risk, not eliminated. Analysis output uses strict Pydantic schemas, rejects model-supplied source metadata, requires chunk-resolvable evidence, and caps risky classification patterns in Python (professional vs personal/skills-only, version floors, experience duration, negated/conflicting evidence, cloud-provider aliases). Chat validates citation membership, source scope, verbatim anchors, server-searched absence claims, and abstains on insufficient evidence. A single optional bounded repair attempt (`LLM_REPAIR_ENABLED=true`) reuses the same evidence and runs full re-validation; it never relaxes checks.
- **Orchestration:** deterministic application flow, not autonomous agents. `ChatFlowService` owns cross-job resolution and final stale checks under the state lock; HTTP routes stay thin and dependency-injected, mapping domain errors to HTTP status codes. Job numbering is shared between backend `job_references.py` and frontend `jobs.ts`, with focused tests.
- **Security and tenancy:** every document/analysis/chat/indexing route derives ownership from verified identity. Outside `development`/`test`, OIDC/JWT bearer verification is required; production startup fails closed on missing PostgreSQL/Redis/HTTPS OIDC/CORS/rate-limit configuration. Dev identity is loopback-only and spoofable by design for local development. Unknown, wrong-owner, and wrong-type IDs return non-enumerating `404`. Uploads enforce extension, size, page/archive/text limits, limited PDF/DOCX/TXT extraction, strict UTF-8; there is no OCR or malware scanning.

## Evaluation

- **New offline LLM evaluation:** `backend/tests/fixtures/offline_llm_eval.json` (`skillbridge-offline-eval-v1`) contains 15 small synthetic fixed-response cases covering direct/partial/missing matches, equivalent cloud terminology, experience depth, conflicting/negated evidence, required-vs-preferred weighting, job-specific and unsupported claims, prompt injection in documents, chat evidence support, abstention, and explicit/ambiguous/unanalyzed cross-job references. Run `..\.venv\Scripts\python.exe -m scripts.evaluate_offline` from `backend` for a concise machine-readable JSON report.
- **What the report separates:** deterministic provider-independent checks (prompt version/identifiers, classification refinements, score, evidence provenance, validation rejection of unsupported/ungrounded output, abstention, cross-job routing) and `live_model_checks.status = "not_executed_offline"` / `live_model_quality = "not_executed_offline"`. Cross-job results distinguish successful answers from valid guidance/refusal, case totals are reported separately from assertion totals, and failures appear in a typed top-level `failure_cases` array. No Bedrock/Titan request is made.
- **Existing deterministic checks:** `evaluate_benchmark` arithmetic/fake-mode golden cases, `evaluate_retrieval`, and `evaluate_chat` remain available. Historical bounded live Bedrock/Titan runs on synthetic text are dated evidence in [docs/evaluation.md](docs/evaluation.md), not measurements of general model accuracy, semantic entailment, or production readiness. Do not read synthetic fixture agreement as live model accuracy.

## Engineering Reflections

### How I used AI development tools

I used ChatGPT and Claude Code primarily for technical reasoning, architectural discussions, and exploring implementation approaches. I used GitHub Copilot to assist with coding tasks.

I treated AI-generated suggestions as inputs to evaluate rather than decisions to accept automatically. I considered the proposed approaches against the project's requirements, implementation complexity, deployment costs, and overall engineering goals.

### Key engineering decisions

One important decision was choosing Amazon Bedrock for LLM integration and a hybrid retrieval approach instead of relying on a single search method.

My reasoning was that relying on only one retrieval strategy could miss relevant information or produce weaker matches between resume content and job requirements. Combining lexical and semantic retrieval offered a way to improve the chances of finding relevant evidence.

I also made a conscious decision to keep development and testing cost-conscious. When an AI-assisted architecture recommendation introduced a more complex production infrastructure with potentially substantial deployment costs, I chose a local Docker-based development and testing approach instead. This allowed me to concentrate on improving the application's functionality and engineering quality without introducing unnecessary infrastructure costs during development.

### Most challenging engineering problem

One of the most challenging problems was distinguishing genuine experience from superficial keyword matches.

For example, a resume might mention a technology in a project description, skills list, or general context without demonstrating that the candidate actually used it professionally. A simple word match could incorrectly interpret that mention as positive evidence.

I wanted the application to consider the context of the resume evidence rather than treating every matching keyword as proof of experience. This influenced my focus on retrieval quality, evidence grounding, and validation of AI-generated assessments.

### What I would do differently

If I were rebuilding SkillBridge, I would focus on three improvements:

1. **User experience:** Spend more time exploring how assessment results, retrieval evidence, reranking outcomes, and deterministic scores are presented to users. The explanation of a result is as important as the score itself.
2. **Prompt evaluation:** Establish a broader and more systematic prompt evaluation process earlier, using diverse examples and edge cases to identify weaknesses in generated responses.
3. **Output quality:** Invest more time in refining the quality, consistency, and usefulness of the generated assessments, while ensuring that conclusions remain supported by the available evidence.

These are areas I would continue improving before considering the application production-ready.

I would also make these engineering changes:

- **Build a human-labelled evaluation set earlier** instead of enriching fixtures and classification heuristics around a small demo set. Contract fixtures are useful, but they are not model-quality evidence.
- **Design the multi-job conversation model explicitly from the start**, with a shared displayed-label contract and end-to-end tests, rather than leaving ambiguous phrasing or implicit switching unresolved.
- **Make reviewer setup and accessibility first-class sooner.** The Docker dev-identity limitation, OIDC setup friction, sparse route/service separation, and an overgrown README should have been addressed before feature polish.
- **Add observability and cost visibility before scale claims.** Request IDs and token logs exist, but production needs metrics/tracing/cost attribution and clear incident behavior.
- **Keep classification rules general and testable.** Reject sample-specific regexes or thresholds; generalize only with adversarial tests and record where heuristics remain imperfect.

## If I took this to production (planned, not implemented)

None of the following is implemented in the current repo; it is a staged plan, not a claim of readiness.

1. **Foundation and trust:** hosted OIDC/IdP integration with tenant-aware authorization, managed PostgreSQL/pgvector and Redis, secrets management, migration/rollback runbooks, audit logging, explicit human review for career advice, and compliance/privacy review for candidate data.
2. **Ingestion and retrieval scale:** asynchronous upload/analysis/embedding jobs with retryable queues, batch/backfill/re-embedding, malware scanning, optional OCR, and ANN indexing once filtered scans grow beyond small datasets.
3. **Observability and reliability:** structured logs/tracing/metrics, prompt/model version tracking, cost attribution and budgets, load/soak/concurrency testing, backup/restore and disaster-recovery drills, incident runbooks, and provider timeout/circuit-breaker policy.
4. **Quality gates:** larger human-labelled evaluation set, prompt regression gates, red-team tests for injection/jailbreaks, and release criteria that distinguish deterministic contract checks from measured model quality.

## AI assistant usage

GitHub Copilot assisted with earlier repository work using tracked repository instructions/skills. ChatGPT and Claude Code were used for technical reasoning and architectural discussions, as described in Engineering Reflections. Later cleanup and remediation work used OpenCode under developer direction. The developer reviewed suggestions and diffs, made architecture/security decisions, and ran/reviewed verification checks; suggestions that added demo-specific rules, weakened validation/security, or overclaimed evidence were rejected. Exact prompts, session dates, model versions, usage percentages, and per-line or per-commit tool attribution are not retained and are not invented here. Tool-usage evidence boundaries and review rules are documented in [docs/ai-usage-log.md](docs/ai-usage-log.md); product-runtime Bedrock/Titan calls are separate and documented in [docs/evaluation.md](docs/evaluation.md).

## Known boundaries and not claimed

- Mock mode is not AI and cannot assess suitability.
- Live model quality, semantic entailment, and prompt-injection resistance are not established by fixed fixtures or the small synthetic pilot.
- Conflicting evidence handling is best-effort; retrieval can miss contradictory passages, and lexical retrieval can miss synonyms.
- No hosted OIDC tenant, real-user load test, production AWS provisioning/deployment, backup/restore drill, or monitoring/alerting stack has been exercised in the current repo state.
- Not implemented: OCR, malware scanning, autonomous agents, MCP, LangChain/LangGraph, A2A, ANN indexing, background job queues.

## Canonical docs

- [docs/evaluation.md](docs/evaluation.md) - offline evaluation, historical live pilot evidence, calibration, metrics and limitations.
- [docs/rag.md](docs/rag.md) - retrieval, embeddings, hybrid ranking, grounding and failure handling.
- [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md) - local/production-like Compose runbook and optional Bedrock setup.
- [docs/ai-usage-log.md](docs/ai-usage-log.md) - evidence-bounded AI coding-assistant usage log and review rules.
- [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md) - readiness gaps and prerequisites (planning reference).
