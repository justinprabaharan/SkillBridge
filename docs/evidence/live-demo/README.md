# Live-mode browser demonstration — 2026-12-14

Genuine screenshots and logs captured from the running SkillBridge AI application
with the real Amazon Bedrock providers. Nothing in this directory is a mock run,
an illustration, or a re-creation.

## Identification

| Field | Value |
| --- | --- |
| Capture date | 2026-12-14 (local machine clock) |
| Repository revision | `b40f00454fea1201e8453b95c11c7cd5443042bf` (`main`), plus the uncommitted evaluation-harness changes described in `docs/INTERVIEW_SCREENING_READINESS.md` |
| Analysis model | Amazon Bedrock `amazon.nova-lite-v1:0` via `converse` |
| Embedding model | Amazon Bedrock `amazon.titan-embed-text-v2:0`, 1024 dimensions, normalized |
| AWS region | `ap-southeast-2` |
| AWS profile | `skillbridge-dev` (STS `GetCallerIdentity` succeeded before the run) |
| Provider mode | Live Bedrock (`LLM_PROVIDER=bedrock`); mock fallback is not enabled anywhere |
| Document store | PostgreSQL + pgvector (`RETRIEVAL_MODE=hybrid`) |
| Database | `pgvector/pgvector` PostgreSQL 17 container `skillbridge-rag-test` on `127.0.0.1:5435` |
| Rate limiting | Redis 7 container `skillbridge-redis-test` on `127.0.0.1:6379` |
| Backend | `uvicorn app.main:app` on `127.0.0.1:8000`, `ENVIRONMENT=development`, loopback development identity |
| Frontend | Vite dev server on `http://127.0.0.1:5173` with `VITE_API_BASE_URL=http://127.0.0.1:8000` |
| Browser | Chrome 158 via the DevTools Protocol at 1280×1000 |
| Test data | Repository synthetic fixtures `demo-data/sample-resume.txt` and `demo-data/sample-job.txt`; no real candidate data |

## Screenshots

| File | Scenario | What it shows |
| --- | --- | --- |
| `screenshots/01-landing-dashboard.png` | Landing/dashboard before any upload, live backend | Real app shell, empty document state, upload controls. The static demo notice still mentions the mock provider because it was hard-coded UI copy at capture time (corrected to mode-neutral copy in the follow-up UI cleanup). The per-result mode label (`YOUR RESULTS` vs `LOCAL MOCK PREVIEW`) is the authoritative mode indicator. |
| `screenshots/02-document-upload.png` | Synthetic resume + job uploaded | `sample-resume.txt` indexed 7/7 chunks and `sample-job.txt` indexed 6/6 chunks, each produced by live Titan V2 embedding calls; both documents selectable. |
| `screenshots/03-live-analysis-evidence.png` | Live structured career analysis of the selected job | `YOUR RESULTS` (AI mode), 62.5% Python-computed alignment, evidence quotes with source file/section/chunk IDs, assessment explanations, resume improvements and skills-to-develop. Nova Lite generated the structured analysis in 11.8 s. |
| `screenshots/04-live-rag-chat-citations.png` | Live grounded RAG follow-up: “Which resume passage mentions AWS services?” | Hybrid retrieval summary (2 keyword + 13 vector candidates, 0 unindexed), 1 cited excerpt of 2 retrieved, the `Cited` badge, and the full retrieved resume excerpt including the AWS/Amazon Bedrock skills line. |
| `screenshots/05-live-insufficient-evidence.png` | Live abstention: “Does the candidate have quantum chemistry experience?” | `relevance_status=uncertain`; the app answers “Retrieved passages could not be verified as relevant, so I cannot answer reliably.” with zero evidence and zero citations. |
| `screenshots/06-live-provider-error.png` | Provider failure during live chat, captured automatically | The UI shows the sanitized error (“The provider could not complete the request or returned invalid output…”) while retaining the previous analysis. No mock answer is substituted. Captured when Nova returned output with invalid citations. |

Each screenshot was produced by `cdp-live-demo.mjs` driving the real browser. The
accompanying text assertions are in `cdp-run.log` (12 PASS, 0 FAIL).

## Observed live results

- Live Titan embeddings stored: 13 (7 resume chunks + 6 job chunks), confirmed in
  the `embeddings` table after the final capture.
- Live Nova analysis: HTTP 200, `YOUR RESULTS`, 62.5% alignment, 8 skill
  assessments, 6 source-verified evidence references, 2 recommendation panels.
- Live hybrid retrieval: 2 lexical and 13 vector candidates for both chat
  questions; 0 unindexed chunks.
- Grounded chat: 1 valid citation returned and badged; citation membership was
  also validated server-side.
- Abstention: unsupported question produced no evidence and no citation.
- Failure handling: across the whole capture session the backend rejected 6
  chat generations — 5 `invalid_citations`, 1 `ungrounded_claim` — with a
  sanitized `502` and a visible UI error. It never fell back to mock mode. Three
  retries of the first question shape failed for the same reason; the simpler
  source-attribution question succeeded. This is a real reliability limitation,
  not a passing quality claim.

## Files

| File | Content |
| --- | --- |
| `backend.log` | Backend request log for the whole capture session, including provider rejection lines |
| `frontend.log` | Vite dev-server startup log |
| `cdp-run.log` | Final browser run, 12 checks passed, 0 failed |
| `ui-transcript.txt` | Text transcript of the final browser run (same checks as `cdp-run.log`) |
| `cdp-live-demo.mjs` | CDP driver used for the capture; reuses `docs/evidence/m4a4/cdp-lib.mjs` |
| `live-benchmark-2026-12-14.json` | Bounded 3-case live benchmark re-run used for the evaluator analysis (2/3 strict) |
| `live-benchmark-2026-12-14-after-remediation.json` | Post-fix benchmark run: **3/3 strict**, 3/3 score, exact labels |
| `live-benchmark-2026-12-14-repeat.json` | Second post-fix run: **3/3 strict**, taxonomy resolved 2 phrase labels |
| `live-reliability-2026-12-14.json` | Bounded chat reliability verifier: 4/4 first-try, 0 rejections; conflicting-evidence case marked OBSERVED |
| `live-reliability-2026-12-14.err` | Backend rejection/repair log for that verifier run; **empty**, because no generation was rejected |
| `chat-diagnostic-2026-12-14.json` | Last diagnostic capture; the preceding run reproduced an analysis `invalid_json` failure |
| `chat-diagnostic-2026-12-14.err` | Diagnostic rejection diagnostics |

## Remediation follow-up (same date)

After the browser capture, live chat reliability was remediated. Details and root
causes are in [LIVE_RELIABILITY_REMEDIATION.md](../../LIVE_RELIABILITY_REMEDIATION.md).
The final bounded live verifier recorded **4/4 first-try chat successes with 0
rejections**: valid citations, grounded alignment, multi-turn follow-up, and
abstention all passed; the conflicting-evidence probe answered one-sidedly and is
reported as **OBSERVED**, not as a pass. Two post-fix benchmark runs passed **3/3
strict checks**. The screenshots above remain the original genuine capture; they
were not regenerated or altered.

## Reproduction

```bash
# 1. Services (project-local Docker)
docker start skillbridge-rag-test skillbridge-redis-test     # 5435 and 6379
cd backend
DATABASE_URL='postgresql+psycopg://<user>:<password>@127.0.0.1:5435/skillbridge_rag_test' \
  ../.venv/Scripts/python.exe -m alembic upgrade head

# 2. Live backend
LLM_PROVIDER=bedrock AWS_PROFILE=skillbridge-dev AWS_REGION=ap-southeast-2 \
BEDROCK_MODEL_ID=amazon.nova-lite-v1:0 EMBEDDING_LIVE_EXECUTION_ENABLED=true \
DOCUMENT_STORE=postgres RETRIEVAL_MODE=hybrid \
DATABASE_URL='postgresql+psycopg://<user>:<password>@127.0.0.1:5435/skillbridge_rag_test' \
REDIS_URL='redis://127.0.0.1:6379/0' CORS_ORIGINS=http://127.0.0.1:5173 \
ENVIRONMENT=development DEVELOPMENT_IDENTITY_ENABLED=true \
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Frontend
cd frontend
VITE_API_BASE_URL=http://127.0.0.1:8000 npm run dev -- --host 127.0.0.1 --port 5173

# 4. Chrome with CDP, then the driver
chrome --remote-debugging-port=9222 --user-data-dir=<temp-profile>
node docs/evidence/live-demo/cdp-live-demo.mjs
```

## Caveats

- This is a loopback development-identity session, not hosted authentication.
- The static notice text mentions the mock provider because of the UI copy at
  capture time; the result mode label (`YOUR RESULTS`) and the API response
  (`mode: "ai"`, verified through the UI text assertions) are the evidence that
  live inference ran. The header notice was made mode-neutral in the follow-up
  UI cleanup, but these historical screenshots were not re-captured.
- Provider output is not deterministic and not generally accurate. The run
  demonstrates real integration, grounding behavior, citations, and abstention
  on one small synthetic corpus.
- Screenshots are viewport/element captures of the real page; the tall result and
  chat sections are captured element-by-element because the page exceeds the
  Chrome DevTools full-page clip limit.
