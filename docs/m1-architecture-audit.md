# SkillBridge AI — M1 Architecture Audit and Learning Plan

**Audit date:** 2026-11-30  
**Scope:** Repository contents, current backend/frontend implementation, configuration, dependencies, tests, documentation, and Git baseline. This is an architecture and risk assessment, not a production-readiness approval. No application code or AWS services were changed or called.

## Corrected V1 scope

This document is superseded by the current product scope for any section that recommends embeddings, FAISS, RAG, Anthropic, or agents as mandatory M1 work. V1 is a single-resume/single-job analyzer using FastAPI, a React/TypeScript frontend, direct bounded extracted text, Amazon Bedrock Converse, Pydantic-validated structured output, and a deterministic Python match score. Embeddings and vector stores are not implemented by default. RAG, LangChain/LangGraph, agents, tool calling, authentication, durable storage, and multi-resume management remain deferred or future enhancements.

The roadmap is:

- **M1 Foundation:** audit; FastAPI; bounded PDF/DOCX/TXT ingestion; owner/document scoping; mock provider; tests.
- **M2 Bedrock integration:** boto3 configuration, Converse, structured output, mock/error tests, synthetic-document experiment.
- **M3 Resume-job intelligence:** skill requirements, match classifications, evidence, weighted deterministic score, gaps, and recommendations.
- **M4 User experience:** two-document upload, Analyze action, loading/errors, results dashboard, and API integration.
- **M5 Quality and evaluation:** synthetic data and metrics for extraction, classification, evidence, score consistency, hallucination, latency, and cost.

## Executive assessment

SkillBridge AI is a useful local prototype with separable ingestion, schemas, retrieval, and provider files, plus a working baseline API and upload UI. It is not yet a genuine LLM or RAG application: the provider abstraction is not wired into the request path, retrieval is lexical, state is process-local, and the analysis/chat responses are deterministic placeholders.

The existing foundation does not need a rewrite to add Bedrock. Keep the FastAPI API, Pydantic domain models, extraction/chunking, and lexical baseline as a fallback/test implementation. Refactor the provider and retrieval seams into explicit contracts, add tenant/document scoping before adding semantic retrieval, and introduce Bedrock behind configuration and dependency injection. Do not send resume content to an LLM until authentication, ownership, retention, and consent decisions are settled.

## Confirmed existing capabilities

- FastAPI exposes health, resume/job upload, document listing/deletion, analysis, and chat endpoints in [`backend/app/main.py`](../backend/app/main.py).
- Upload supports PDF, DOCX, and TXT by filename extension. PDF extraction uses PyMuPDF; DOCX extraction uses `python-docx`; text normalization and character-based chunking are in [`backend/app/ingestion.py`](../backend/app/ingestion.py).
- Chunks contain an ID, document ID, document type, text, and optional page/section metadata in [`backend/app/models.py`](../backend/app/models.py). Chunk IDs are associated with their document ID.
- The process-local `ChunkStore` can filter by `DocumentType` and remove chunks for a document in [`backend/app/store.py`](../backend/app/store.py).
- Matching and retrieval are deterministic lexical baselines. They require no model credentials or paid service.
- [`backend/app/providers.py`](../backend/app/providers.py) defines a `GenerationResult`, a mock provider, and a provider factory. The factory currently supports only `mock`.
- The React UI uploads files to a hard-coded local API URL. It does not expose analysis, chat, listing, or deletion flows in [`frontend/src/main.tsx`](../frontend/src/main.tsx).
- Configuration fields for provider/model names and AWS region exist in [`backend/app/config.py`](../backend/app/config.py); a template is present at [`backend/.env.example`](../backend/.env.example).
- Existing documentation correctly calls out the local store and lexical retrieval limitations; see [`README.md`](../README.md), [`docs/architecture.md`](architecture.md), and [`docs/production-readiness.md`](production-readiness.md).
- Verification performed during this audit: `python -m pytest -q backend\tests` passed (**4 passed**); `npm.cmd run build` from `frontend\` passed (TypeScript build and Vite production bundle). No real AWS or paid model calls were made.
- Git contains one initial commit that adds only `.gitattributes`. At audit time, the application source, documentation, and other project files were untracked. This means repository history does not provide a reliable change trail for the current implementation.

## Missing capabilities

- No Bedrock or Anthropic adapter is implemented, and provider construction is not used by the API request path.
- There are no embeddings, vector index, semantic search, retrieval-augmented generation, prompt management/versioning, or model-output validation.
- `AnalysisResponse` and `ChatResponse` are typed API shapes, but current analysis/chat do not call a model or validate generated output.
- Document ownership, user identity, authorization, durable persistence, retention policy, and deletion verification are absent.
- Retrieval filters by document type only, not owner, active resume, or selected job. Analysis aggregates all resume chunks in the process.
- The frontend does not consume analysis/chat results and has no configurable API base URL.
- Tests cover normalization, chunk metadata/parameter validation, and document-type filtering only. There are no endpoint, security, provider, ranking, model-output, or evaluation-dataset tests.
- No evaluation dataset, model-quality baseline, latency/cost baseline, or prompt regression suite exists.
- There is no malware scanning, parser resource isolation, rate limiting, authentication, operational monitoring, or audit trail.
- `python-dotenv` and `boto3` are absent from [`backend/requirements.txt`](../backend/requirements.txt). FAISS is not a dependency.

## Assumptions requiring verification

1. **AWS account and model access:** no account, role, region, Bedrock model access, model agreement, quotas, or inference-profile configuration was provided or verified. Do not treat any particular model as available.
2. **Target runtime:** FAISS wheel availability and support must be verified for the actual development, CI, and deployment operating systems and Python versions before adopting it.
3. **Product identity model:** it is not established whether the first M1 is single-user local-only, authenticated multi-user, or an internal pilot. This affects ownership, persistence, retention, and deployment choices.
4. **Data policy:** resume/job-document consent, allowed retention, deletion guarantees, encryption expectations, and whether document text may be sent to a third-party model service need owner/legal review.
5. **Current environment setup:** `Settings` uses `env_file=".env"` but the README tells the developer to copy `backend\.env.example` to `backend\.env`. Pydantic Settings resolves a relative env-file path from the process working directory, and the documented Uvicorn command is run from the repository root. Confirm and standardize the intended working directory/path. In addition, `.env` loading through Pydantic Settings requires the optional `python-dotenv` package; it is not listed in current requirements.
6. **Optional integrations:** the configuration includes Anthropic API-key/model fields, but there is no corresponding adapter or dependency. Confirm whether Anthropic is a real near-term requirement or remove/defer those settings when implementation begins.
7. **Git state:** the current files are untracked against the initial commit. Confirm that this is an intentional repository setup before relying on diffs or milestones to preserve project history.

## Current architecture diagram

```text
React/Vite browser
  └── upload only (hard-coded http://localhost:8000)
        ↓
FastAPI routes (global process memory; no authentication/ownership)
  ├── file extension/size checks → PDF/DOCX/TXT extraction → normalize/chunk
  │                                                      └── Document + Chunk
  ├── ChunkStore (in-memory, lexical overlap ranking, optional type filter)
  ├── analysis route (global resume keyword overlap with selected job terms)
  └── chat route (resume lexical search; canned answer)

providers.py: mock factory/interface-like base exists, but routes do not call it
Storage: Python dictionaries + in-memory ChunkStore; lost on process restart
```

### Existing implementation assessment

| Area | Assessment |
|---|---|
| Provider modularity | **Partial.** A base class and factory are a starting seam, but the base class is not an enforced Python interface/ABC, there is no typed configuration contract beyond text prompts, and no caller injects it into analysis/chat. Adding Bedrock will require wiring the seam and defining error/timeout/structured-output behavior, not replacing the API. |
| Mock isolation | **Partial.** The mock is isolated in `providers.py` and is a safe local default, but it is currently unused. Its result is a fixed text string and there is no contract test or API-level provider injection. |
| Extraction/validation | **Basic, not robust enough for untrusted production uploads.** The extension allowlist and configured maximum size exist, but the entire upload is read before size validation, extension is the main file-type check, and parser exceptions beyond the explicitly caught `RuntimeError`/`ValueError` may escape as server errors. TXT uses replacement decoding for invalid UTF-8. Empty or image-only documents can be accepted with no useful text. DOCX extracts paragraphs but not tables; no OCR is present. |
| Chunk representation | Each chunk carries document ID/type and optional page/section, but section is never populated. Chunking uses fixed character windows, independently per page; it can split sentences/requirements and does not preserve source character offsets. There is no owner, version, checksum, extraction status, or embedding metadata. |
| Retrieval | **Lexical only.** `ChunkStore.search` tokenizes query and chunk text, ranks by shared distinct token count, and uses chunk ID as a tie-breaker. It has no semantic embeddings, BM25 weighting, reranking, score threshold, or relevance evaluation. It may return zero-overlap chunks when fewer than `top_k` matching chunks exist. |
| Resume/job isolation | **Type-only filtering is not user isolation.** Analysis chooses the requested job but searches all resume chunks in memory; chat searches all resume chunks. Any caller can list every document and its chunks or delete any known document ID. |
| Deletion/storage | Deleting a document removes in-process dictionary and matching chunks. There is no durable storage today, identity/authorization, or verification across a future persistent index; restart currently loses all state. |
| API/frontend | Routes exist for all listed operations, but the UI only uploads files and reports success/failure; it neither selects a resume/job pair nor requests/visualizes analysis. API URL is hard-coded. |
| Configuration/dependencies | AWS and provider settings are placeholders. No Bedrock SDK, FAISS, or Anthropic dependency is installed. Relative `.env` loading setup needs alignment with the README. |
| Git/test baseline | Four backend tests and the frontend production build passed in this audit. Current Git history is not useful for reviewing the source because the source and docs are untracked. |

## Security considerations

These are concrete gaps in the current prototype, not proof of exploitation:

1. **Cross-document exposure (high priority before shared use):** unauthenticated document listing returns full `Document` objects including all chunks; analysis/chat search all resumes; deletion is not owner-scoped. Add authentication and enforce owner/document IDs in every query, retrieval, response, and deletion path before multi-user use or sending content to Bedrock.
2. **Upload resource exhaustion:** `await upload.read()` loads the complete body before checking the size cap. Enforce a streaming/ASGI request limit before buffering; also cap page count, extracted text, archive expansion, and parser time/memory. Treat client MIME and filename as untrusted; inspect signatures and keep parser libraries current.
3. **Parser failure handling:** malformed or adversarial PDFs/DOCX may raise exceptions not mapped to a controlled client error. Add explicit supported exception handling, parser isolation where deployment warrants it, and tests for corrupt/empty/encrypted/oversized inputs. Do not hide unexpected server faults behind broad catches.
4. **Sensitive resume data:** define consent, retention, deletion, encryption-in-transit/at-rest, backups, logs, and incident response before persistence. Avoid storing raw document text in application logs, traces, or exception messages.
5. **Prompt injection and untrusted evidence:** resumes and job descriptions can contain instruction-like text. Treat retrieved chunks as untrusted data, not instructions; keep system policy separate, constrain the model to supplied evidence, and validate every cited chunk ID against the retrieval set. Produce quotes from stored source text, not model-invented quotes.
6. **Secrets and local config:** continue using environment/role-based credentials; never commit `.env` or AWS keys. `.env` is ignored, but `.env.example` should remain placeholder-only. In deployed AWS environments prefer workload IAM roles and the SDK credential chain over long-lived access keys.
7. **CORS is not access control:** the development origin restriction does not protect API routes. Add authentication/authorization and production-specific origin configuration independently.

## Proposed M1 architecture

```text
React/Vite
  └── authenticated API calls; selected active resume + selected job
        ↓
FastAPI application/service layer
  ├── Auth/owner-scoped DocumentRepository
  ├── bounded upload → validated extraction → normalized chunks + source offsets
  ├── EmbeddingProvider (Bedrock embedding model; same model/version for query/docs)
  ├── VectorStore interface
  │     └── local FAISS adapter + metadata/docstore sidecar
  └── Analysis/Chat orchestration
        ├── query/requirements → retrieval filtered by owner + selected document IDs
        ├── evidence bundle (chunk ID, exact text/span, document, page/section)
        ├── versioned prompt → configurable LLMProvider
        │     └── Bedrock Converse adapter (mock retained for offline tests)
        ├── Pydantic schema validation + citation/evidence membership checks
        └── API response with answer, uncertainty, evidence, and model metadata

Storage abstractions keep API/services independent of local FAISS and in-memory
metadata. M1 can remain a single-process/local prototype; durable multi-user
storage and deployment are separate approval gates, not implied by FAISS.
```

### Architectural recommendations

#### 1. Keep the application; formalize provider and service boundaries

- **Problem solved:** Current API logic is directly coupled to module-level dictionaries and the lexical store; the provider file is not connected to routes.
- **Recommended:** Retain FastAPI, Pydantic models, extraction/chunking, and mock/local behavior. Define small typed provider contracts for generation and embeddings; inject configured adapters into an analysis service. Use explicit provider errors/timeouts and configuration validation. Keep the deterministic baseline available for offline development and regression comparison.
- **Alternatives:** Replace the backend or build a provider registry/plugin framework. Neither is warranted for a single Bedrock integration.
- **Trade-offs:** A small amount of dependency injection/interface code now, in exchange for isolated adapters and testable orchestration. Avoid abstracting every helper.
- **Senior engineer takeaway:** An interface is useful only when the production path calls through it and contract tests prove implementations can be substituted. A class named `Provider` alone is not modular architecture.

#### 2. Add Bedrock Converse through boto3; keep provider selection explicit

- **Problem solved:** No production generation adapter exists.
- **Recommended:** Add a Bedrock Runtime adapter using boto3 Converse, configured with region and model/inference-profile ID; keep `mock` as default until a deliberate configuration change. Construct the boto3 client once per application lifecycle, use SDK role credentials, configure bounded timeouts/retries, and surface provider errors without returning a success-shaped fallback.
- **Alternatives:** Direct provider SDKs, a hosted gateway, or a self-hosted model. These change operational, privacy, and cost profiles. Keep Anthropic as a separate provider only if it is an owner-approved requirement.
- **Trade-offs:** Bedrock simplifies AWS IAM integration and avoids application-managed API keys, but model availability, throughput, supported output modes, regional behavior, cost, and quotas vary. Converse is not a guarantee of identical model behavior.
- **Senior engineer takeaway:** Keep provider-neutral domain outputs but allow model-specific request adapters/capability flags. Do not assume prompt, JSON mode, tool use, or streaming parity across models.

#### 3. Add an embedding adapter and a FAISS-backed `VectorStore` behind a port

- **Problem solved:** Lexical overlap misses synonyms, paraphrases, and semantically related experience.
- **Recommended:** Add a `VectorStore` contract and a local FAISS implementation for M1, with a metadata map/docstore that retains chunk text and document/owner/page fields. Filter by owner and exact active document IDs before returning candidates; validate metadata again after search. Keep metadata persistence and vector persistence coordinated, and document rebuild/deletion behavior.
- **Alternatives:** Continue lexical/BM25; use a managed vector database; use a simpler exact cosine search for a very small corpus. Lexical retrieval is a useful baseline; a managed database adds deployment cost and operational complexity.
- **Trade-offs:** FAISS is fast and local but not a metadata database, authorization system, or durable multi-user service. Native wheel/platform support, index updates/deletion, concurrent writes, and backup/rebuilds need design. Embeddings add paid calls and privacy transfer to Bedrock.
- **Senior engineer takeaway:** Embeddings are meaningful only when query and indexed text use compatible model/version, dimensions, normalization, and distance metric. Store that metadata and rebuild on incompatible model changes. Evaluate retrieval, not just whether vectors can be created.

#### 4. Use evidence-aware retrieval and schema-validated answers

- **Problem solved:** A fluent answer can overstate relevance or cite unsupported claims.
- **Recommended:** For job analysis, derive requirement-level queries from the selected job and retrieve evidence only from the selected resume, scoped by owner. For chat, retrieve against the question under the same scope. Pass a bounded evidence bundle to the model; require claims to cite candidate chunk IDs; validate the response with Pydantic and reject citations not in the retrieved set. Return exact source snippets from stored chunks and explicit uncertainty when evidence is absent.
- **Alternatives:** Generate free-form prose and attach nearest chunks afterward, or rely on model self-reported citations. Both are simpler but make unsupported citations harder to detect.
- **Trade-offs:** More orchestration and stricter outputs may produce abstentions or validation errors. That is preferable to unsupported career claims. Structured output availability varies by model, so retain server-side validation regardless.
- **Senior engineer takeaway:** Schema validity does not establish truth. Validate syntax, field constraints, evidence membership, and product policy separately; evaluate factual grounding with reviewed examples.

#### 5. Improve source-aware chunking and extraction incrementally

- **Problem solved:** Character windows can split evidence and have weak provenance; malformed/empty documents may be accepted.
- **Recommended:** Preserve page/section and source offsets, add extraction diagnostics, define empty-document behavior, and test parser failures. Prefer section/paragraph-aware splitting with a bounded token/character fallback. Add table extraction for DOCX only if real resumes/job descriptions require it; make OCR a separate future decision.
- **Alternatives:** Keep current character windows for a very small baseline or add a document-ingestion framework. The first is low effort but lower evidence quality; the second adds dependencies and complexity.
- **Trade-offs:** Better segmentation improves retrieval and quoting but takes more parser-specific work and requires reindexing existing chunks.
- **Senior engineer takeaway:** Provenance must survive extraction, chunking, embedding, retrieval, and response generation. If source offsets are discarded early, citations become approximate.

#### 6. Keep application storage replaceable; do not pretend local FAISS is production storage

- **Problem solved:** Process-local dictionaries disappear on restart and cannot isolate concurrent users or workers.
- **Recommended:** Define narrow document/metadata and vector-store boundaries now. For a local M1, keep a clearly labeled local adapter. Choose durable object/metadata storage only after retention, ownership, deployment, and deletion requirements are approved.
- **Alternatives:** Use FAISS files plus JSON/SQLite for a single-user local pilot; adopt managed object/database/vector services for a deployed multi-user product.
- **Trade-offs:** Abstraction adds a little code; durable storage adds infrastructure, migration, encryption, backup, access-control, and deletion obligations.
- **Senior engineer takeaway:** A storage interface does not itself make the system durable or secure. Treat vector index, source documents, metadata, backups, and deletion as one lifecycle.

#### 7. Version prompts and evaluate before widening access

- **Problem solved:** Prompt edits and model changes can silently change relevance, safety, and output shape.
- **Recommended:** Store prompts in versioned source files or constants with explicit IDs; include prompt/provider/model/config version in evaluation output. Build a small synthetic or owner-approved, de-identified evaluation set before using real resumes. Require reviewed evidence and prompt-injection cases.
- **Alternatives:** Rely on manual spot checks; use an LLM judge alone. Manual checks do not scale; an LLM judge can share model biases and must not be the only metric.
- **Trade-offs:** Maintaining examples and review takes time, but gives a reproducible quality gate before model or prompt changes.
- **Senior engineer takeaway:** RAG quality is often retrieval quality plus evidence handling, not prompt cleverness. Measure retrieval and answer quality as separate stages.

## Recommended dependency additions

| Dependency | Purpose | Recommendation / caveat |
|---|---|---|
| `boto3` | AWS SDK and Bedrock Runtime Converse/embedding calls | Add and pin a tested compatible range. Use IAM role/default credential chain; never put credentials in the manifest or source. |
| `faiss-cpu` | Local vector similarity index | Add only after confirming wheels/build support for target Python/OS and CI. Keep it behind the vector-store adapter; do not let API/service code depend on FAISS types. |
| `python-dotenv` | Allows Pydantic Settings to read `.env` when `env_file` is configured | Add if file-based local configuration is retained. Also align the configured path with the README's `backend\.env` instructions. |
| Existing `pydantic` / `pydantic-settings` | Domain/API and configuration validation | Already present; reuse for model-response schemas and startup settings checks. |
| Existing PyMuPDF / `python-docx` | PDF and DOCX text extraction | Retain and improve tests/error handling; do not replace without evidence. |
| `pytest`, `httpx` | Backend/unit and FastAPI endpoint tests | Already present; use for provider fakes, upload validation, scope, and response contract tests. |

No LangChain/LangGraph addition is recommended for M1. Direct boto3 and small explicit retrieval/orchestration functions are easier to inspect, test, and operate here.

### When LangChain or LangGraph may become useful

- **LangChain** may help if the product later needs several interchangeable retrievers/vector databases, many standardized integrations, or a team already operates its abstractions. It also brings dependency surface and abstraction overhead; using it now would not solve ownership, evidence validation, or evaluation by itself.
- **LangGraph** may help if workflows become genuinely stateful and multi-step—for example, human approval, resumable long-running research, conditional tool loops, or durable conversation state. The current bounded flow (retrieve → generate → validate) does not justify a graph runtime.

## AWS permissions and configuration

### Runtime permissions

- Grant the application runtime role only the Bedrock invocation action required by the chosen calls—normally `bedrock:InvokeModel` for Converse and embedding inference. Add `bedrock:InvokeModelWithResponseStream` only if streaming is intentionally implemented.
- Scope permissions to the selected foundation-model and/or inference-profile resources where the service and chosen model support resource-level restrictions. Verify the exact resource ARN and regional requirements against current AWS IAM/Bedrock documentation at implementation time.
- Do not grant broad account administration or model-listing permissions to the runtime. Discovery may be done separately by an authorized operator.
- Use an execution role/instance or task role in AWS. For local development, use an approved AWS SDK credential provider (for example, an existing local profile/SSO session); never commit credentials or echo them in logs.
- Verify model access, provider terms, region, quota, and any model-specific agreement before enabling calls. No account or model availability is assumed by this audit.

### Configuration

Use environment variables or a managed secret/configuration service. Candidate settings include `LLM_PROVIDER`, `AWS_REGION`, `BEDROCK_MODEL_ID`, a separate embedding model ID, request timeout/retry limits, and feature gates. Validate required settings at startup when `bedrock` is selected; do not silently fall back to mock if production configuration is invalid. The mock provider should remain the default for local tests until an explicit owner-approved rollout.

## Bedrock model selection criteria

Select generation and embedding models independently. Compare only models actually enabled/available to the approved account and region.

- **Generation:** evidence-grounding quality on the evaluation set; instruction following and prompt-injection behavior; validated structured-output support; context window; latency/throughput and quotas; cost at expected input/output volume; language support; required safety controls; regional and inference-profile behavior.
- **Embeddings:** semantic retrieval quality on the SkillBridge evaluation set; languages; input limits; output vector dimension; normalization and similarity metric guidance; batch/throughput limits; latency and cost; compatibility with selected FAISS index; versioning/re-embedding cost.
- **Operational rule:** evaluate at least one candidate against an explicitly recorded lexical baseline. Record the exact model ID/profile, region, dimensions, prompt version, dataset version, and retrieval parameters for every run. Model availability and prices are account/region/time dependent and must be checked before approval.

## Proposed RAG workflow

1. **Authenticate and authorize.** Resolve the caller's user/tenant identity; only process documents they own.
2. **Validate upload safely.** Stream with a hard byte limit; validate allowed content signatures/extensions; handle parser exceptions; cap pages, expanded archive size, extraction size, and processing time.
3. **Extract with provenance.** Produce normalized text plus page/section and source offsets. Reject or explicitly mark documents with no extractable text.
4. **Chunk and persist metadata.** Create stable chunk IDs linked to document ID, owner, document type, source location, extraction version, and embedding version.
5. **Embed and index.** Embed chunks with the configured Bedrock embedding model and upsert vectors plus metadata through a `VectorStore` adapter. Do not mix incompatible embedding versions/dimensions in one index without explicit partitioning.
6. **Scope the task.** Analysis uses exactly one selected resume and one selected job. Chat uses the selected resume and, when relevant, selected job. Never query all resumes by type alone.
7. **Retrieve evidence.** Convert each job requirement or question into one or more bounded searches; apply owner/document/type filters; optionally combine lexical and semantic retrieval; return ranked chunks with scores and provenance. Start with a simple top-k and tune only against evaluation results.
8. **Generate with constrained context.** Use a versioned system prompt and a compact evidence bundle. Treat all document text as untrusted quoted data. Ask for structured claims, uncertainty, and chunk IDs—not free-form invented quotations.
9. **Validate and construct the response.** Parse into Pydantic schemas; check citation IDs are among retrieved chunks; derive exact quotes from stored chunk text; reject/abstain on invalid or unsupported output with an explicit error or safe uncertainty response.
10. **Measure and log safely.** Record non-sensitive operational metadata (latency, provider/model/prompt version, token usage when returned, retrieval IDs/scores, validation outcome). Avoid logging raw resume content or secrets.
11. **Delete consistently.** Remove source, metadata, vectors, caches, and applicable backups according to the approved retention policy; verify deletion and record an audit event without retaining the deleted document text.

## Testing and evaluation strategy

### Engineering tests to add

- API tests for successful upload, list/delete, unsupported extension, over-limit streaming upload, corrupt PDF/DOCX, empty extraction, and controlled parser errors.
- Isolation tests proving one owner cannot list, analyze, retrieve, cite, or delete another owner's documents, and analysis only sees the selected resume/job pair.
- Store contract tests for ranking, zero-overlap behavior, top-k boundaries, metadata filters, document deletion, and index/metadata consistency.
- Provider contract tests with a fake Bedrock client: request construction, timeout/retry/error mapping, token metadata, malformed response, and no real network calls.
- Embedding adapter tests for vector dimensions, normalization/metric expectations, and model-version compatibility. Use deterministic fake vectors in unit tests.
- Structured-output tests for missing fields, wrong types, invalid enum/value, duplicate or unknown citations, and a model answer unsupported by retrieved evidence.
- Prompt-injection cases in resume/job content; verify the system retains product constraints and does not treat document instructions as policy.
- Frontend tests later for API base configuration, analysis states/errors, evidence rendering, and document selection; the current UI only uploads.

### Evaluation dataset and gates

Create a small reviewed, synthetic or consented/de-identified dataset covering: direct skill match, synonym/transferable experience, genuine gap, irrelevant evidence, missing information, conflicting evidence, unsupported claim rejection, job/resume cross-contamination, prompt injection, malformed model output, and incomplete extraction. Keep dataset provenance and access restrictions explicit.

Track separately:

- Retrieval: recall@k/precision@k on relevant chunks; document-scope leakage (must be zero); evidence coverage by requirement.
- Generation: schema-valid rate; citation membership/quote accuracy; human-rated claim support and usefulness; unsupported-claim rate; appropriate uncertainty/abstention.
- Operations: latency, error/retry rate, input/output tokens and estimated cost, embedding throughput, and index rebuild/deletion correctness.

Do not treat an LLM judge, a passing schema, or a successful API response as proof of factual grounding. Use human-reviewed examples for release gates and report dataset limitations. Keep deterministic tests offline; reserve real Bedrock tests for an explicitly approved, opt-in, cost-limited integration environment.

## Prioritized M1 implementation milestones

1. **Baseline and ownership decisions (blocking).** Commit/establish the current source baseline; decide single-user vs multi-user scope, authentication, document ownership, consent, retention, deletion, and whether real resume data is allowed in the pilot.
2. **Harden ingestion and API boundaries.** Add streaming request limits, parser error handling, extraction diagnostics, owner-scoped endpoints/repositories, selected-document IDs, and API tests. Do not connect real provider calls before scope isolation is tested.
3. **Formalize provider/configuration contracts.** Inject mock and provider implementations through an analysis service; validate settings at startup; fix `.env` resolution; add `python-dotenv` if needed; add contract tests. Keep mock the default.
4. **Implement Bedrock generation adapter.** Add boto3 Converse, approved model/profile and region configuration, least-privilege role policy, bounded timeouts/retries, structured response parsing, and fake-client tests. Do not make paid calls as part of ordinary CI.
5. **Implement embeddings and local FAISS adapter.** Confirm OS/Python compatibility, choose model(s) only after account/region verification, add metadata mapping and reindex/deletion behavior, and test via fake vectors plus a small local retrieval fixture.
6. **Build evidence-aware RAG and validated responses.** Retrieve per job requirement within selected resume scope; produce evidence bundles; version prompts; validate Pydantic output and citation membership; retain lexical baseline as a comparator/fallback explicitly reported as such.
7. **Evaluate and iterate.** Run the reviewed dataset against lexical and semantic retrieval, then provider/model/prompt candidates. Fix measurable retrieval, grounding, safety, and latency failures before expanding access.
8. **Integrate the frontend and pilot gate.** Add configurable API base URL, document/job/resume selection, analysis/chat evidence display, loading/error states, and accessibility checks. Conduct privacy/security/cost review before any external pilot.

## Decisions requiring project-owner approval

1. Is M1 strictly single-user/local, or must it support authenticated multiple users from its first usable release?
2. What authentication and user/tenant ownership model should be used? Who can view/list/delete each uploaded document?
3. May resume/job contents be sent to Amazon Bedrock? What consent, retention period, deletion guarantee, and data residency constraints apply?
4. Which AWS account/role and region may be used, and who will verify model access, IAM policy, quota, pricing, and provider terms? No account/model choice is inferred here.
5. Should M1 support Bedrock only, or is Anthropic a genuine required second provider? If so, what is the reason and credential-management policy?
6. Is local FAISS sufficient for the M1 pilot, and which deployment OS/Python version must it support? Is persistent local index data expected to survive restarts?
7. What evaluation dataset may be used (synthetic only, or owner-consented/de-identified examples), and who approves relevance, grounding, and safety thresholds?
8. Should OCR for scanned resumes/job descriptions be explicitly out of scope for M1?

## Recommendation in one sentence

Preserve the working FastAPI/React foundation and deterministic baseline; first make document access owner-scoped and ingestion bounded, then wire a tested provider contract to Bedrock Converse and a separately evaluated embedding/FAISS adapter, with evidence and schema validation before any real-user pilot.

## M1.1.2 follow-up: resource safeguards and document association

The audit findings above describe the implementation at the time of the audit. M1.1.2 adds configurable limits for PDF page count, DOCX expanded archive size, individual DOCX entry size, DOCX entry count, and extracted text size. DOCX archive metadata is inspected before parsing and archive members are not extracted to disk; over-limit content is rejected rather than truncated. Parser failures covered by the supported PDF/ZIP/DOCX exception handling return validation errors.

Analysis now requires an explicit `resume_id` with the selected job ID. Both documents are checked against the current owner and their expected types, and retrieval is restricted to that one resume. Chat also requires a selected resume and validates an optional job ID, preventing retrieval from combining the owner's unrelated resumes. These checks do not change the development identity into authentication.

There is no parser timeout or hard CPU/memory ceiling. The current API invokes synchronous parsers in-process; a hard deadline and resource enforcement require worker-process or container isolation and deployment controls. Documents and chunks remain in memory only. Deletion removes entries from the in-process document map and chunk store, but is not secure memory erasure and does not cover multipart temporary spooling or future durable storage and backups. Retention and consent decisions remain unapproved owner decisions; no duration or policy is assumed.
