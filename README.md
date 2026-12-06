# SkillBridge AI

SkillBridge AI is a candidate-facing Resume vs Job Description Analyzer: upload a resume and multiple job descriptions, select a job, and request a comparison or ask follow-up questions. It does not make hiring or rejection decisions.

## Current milestone

The foundation (M1) includes:

- FastAPI upload, listing, deletion, health, structured analysis, and baseline chat endpoints.
- PDF, DOCX, and TXT extraction with structure-aware, provenance-preserving chunks.
- Deterministic BM25 lexical retrieval scoped to the selected resume and job documents.
- A provider boundary with a safe local mock provider.
- Optional hybrid retrieval with indexing status, owner-scoped retry, and structured chat citations.
- A React/Vite workflow to reuse a resume across selected jobs and ask job-specific questions.
- Focused ingestion and retrieval tests.

M2 adds an optional boto3 Bedrock Runtime Converse provider. M3.1 uses that provider for structured analysis and scores the validated result in Python. A direct Converse call has been reported for the configuration below, but that report has not been independently verified here. Live Bedrock inference through SkillBridge, full application analysis, and model answer quality remain unverified.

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

Open `http://127.0.0.1:5173`. The commands above explicitly select mock mode and match the browser origin to CORS, even if environment settings differ. If either port is in use, do not stop another user's process; free the port with permission from the person responsible for that process or use a separately configured loopback instance. The frontend uses `http://localhost:8000` by default; set `VITE_API_BASE_URL` before starting Vite to use another local backend origin. Vite embeds this value at build time; restart the dev server or rebuild after changing it. The frontend sends `X-Development-User: development-user` on API requests. This header is spoofable and is **not authentication**. The backend accepts it only in `ENVIRONMENT=development` (the default) over loopback peer connections, and rejects known forwarding headers, including when a live provider is configured. A local proxy or tunnel that strips forwarding headers can make remote requests appear to originate from loopback; peer-address checking cannot eliminate this risk. Shared or production deployment requires a separate real-authentication design. `CORS_ORIGINS` is a comma-separated list of allowed frontend origins and defaults to `http://localhost:5173`; update it when using a different local hostname or port, then restart the backend.

### Using the application

1. Upload a resume and two job descriptions in PDF, DOCX, or UTF-8 TXT format. Upload jobs one at a time; each remains in the list. The backend default size limit is 10 MB per file, configurable with `MAX_UPLOAD_SIZE_MB`. For synthetic examples use `demo-data\sample-resume.txt`, `demo-data\sample-job.txt`, and `demo-data\sample-job-2.txt`.
2. Select the resume and first job, then **Analyze selected job**. Select the second job and analyze again. Selecting a different document clears the previous result and answer.
3. Ask a question under the selected job, for example about experience alignment, missing skills, weaknesses, or interview preparation. After changing either selection, analyze again before asking about that pair. Delete buttons remove documents from the backend.
4. Review the result critically. In mock mode the result is only a word-overlap preview, with no score or reliable answer. In Bedrock mode the score is not a hiring probability, and generated answers and recommendations may be incorrect.

By default the prototype keeps uploaded documents, extracted text and chunks in backend process memory until the backend restarts or a document is deleted. The latest analysis per development identity and document pair is always process-local. Refreshing the page reloads the document list but loses the selections and displayed analysis. There is no authentication. Bedrock analysis and chat require configured AWS credentials, permission, model access and network connectivity, can incur charges, and send extracted document text or retrieved excerpts to AWS. See the Bedrock section below before enabling it.

### PostgreSQL document storage (optional)

Set `DOCUMENT_STORE=postgres` and configure `DATABASE_URL` to store documents and chunks in PostgreSQL. PostgreSQL mode fails if the URL is missing or migrations have not been applied. Apply migrations first with `cd backend` then `alembic upgrade head`. Integration tests require an explicit URL for `127.0.0.1:5434/skillbridge_test` or `127.0.0.1:5435/skillbridge_rag_test` and verify the database identity before migration. The existing PostgreSQL test container uses tmpfs, so its data is not persistent across container restarts; persistent storage is future work. Chat retrieval is BM25 lexical ranking by default, scoped to the owner and the document's current version. Set `RETRIEVAL_MODE=hybrid` to also use pgvector similarity search; see [docs/rag.md](docs/rag.md). Analyses and document-version invalidation counters remain process-local. The default is `DOCUMENT_STORE=memory`.

### Frontend verification

From `frontend`, run `npm.cmd test` to check the local-only server configuration and `npm.cmd run build` to type-check and create a build; the build is not approval for production deployment. With mock mode, use the three synthetic example files to check that both jobs remain selectable, each preview displays its own job, and chat clearly labels its limitations. Unsupported and invalid files should show errors. Only with separately approved, configured Bedrock access and synthetic inputs, verify generated analyses and answers against both documents. Mock verification does not establish model quality or live Bedrock access.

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

Chat checks the submitted analysis against the latest result for the selected document pair. By default it uses deterministic BM25 lexical ranking on existing page-aware chunks (at most 900 characters each), restricted to those two documents, and sends up to three excerpts per document (at most 5,400 excerpt characters total), plus a question capped at 2,000 characters and reference metadata. With `RETRIEVAL_MODE=hybrid`, vector results can re-rank lexically supported chunks but vector-only results are withheld and chat abstains when relevance is uncertain; the response adds `relevance_status` to retrieval metadata. A failed query embedding returns 503 and does not fall back to BM25. Chat output must match a structured schema, and cited chunk IDs must belong to the retrieved evidence; membership validation does not prove semantic entailment. See [docs/rag.md](docs/rag.md). This excerpt cap applies only to chat. Structured analysis sends the full selected resume and job text, plus the resume's chunk-addressed evidence representation and schema; there is no separate prompt-token preflight, and extracted text is limited to 1,000,000 characters per document by default (`MAX_EXTRACTED_TEXT_CHARS`). Model context limits may still reject a large analysis. The prompt distinguishes job requirements from resume evidence, labels uploaded text as untrusted data, and instructs the model not to invent years of experience. Lexical retrieval can miss synonyms and can match text that does not answer the question. Mock chat remains a labeled non-AI preview and does not reliably answer questions.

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

BM25 is the default because retrieval is limited to the selected documents and deterministic lexical ranking needs neither an embedding model nor a vector service. Lexical retrieval can miss synonyms, so an optional hybrid mode adds pgvector similarity search over Titan embeddings stored in PostgreSQL; it is offline and PostgreSQL integration tested but not verified against live Bedrock. See [docs/rag.md](docs/rag.md).

## V1 roadmap

1. **M1 Foundation:** architecture audit, FastAPI foundation, document ingestion and validation, ownership scoping, resource safeguards, mock provider, and tests.
2. **M2 Bedrock integration:** AWS configuration, boto3 Bedrock Runtime Converse integration, and offline mock/error-handling tests. A direct Converse call has been reported; application integration remains unverified live.
3. **M3 Resume-job intelligence:** structured requirements, evidence classification, deterministic weighted scoring, and recommendations; real-model evaluation remains outstanding.
4. **M4 User experience:** one-resume/multi-job workflow, loading/error states, and an evidence and skill-gap dashboard; live provider validation remains outstanding.
5. **M5 Quality and evaluation:** synthetic datasets, extraction/classification/evidence/score metrics, hallucination checks, latency, and cost tracking.

Agents, LangChain/LangGraph and tool calling remain deferred. Hybrid retrieval with pgvector is optional and described in [docs/rag.md](docs/rag.md). Document storage is process-local unless `DOCUMENT_STORE=postgres` is set; authentication remains a future enhancement.

Synthetic evaluation datasets and deterministic offline score-arithmetic checks exist, but they do not establish model accuracy. Live model-quality evaluation remains unverified. See the [evaluation documentation](docs/evaluation.md).
