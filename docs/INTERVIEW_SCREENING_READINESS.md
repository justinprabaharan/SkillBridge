# Interview Screening Readiness: Post-Push Audit (Historical)

> **Historical document — audit date 2026-12-14, commit `b40f004`.** This report
> records the repository state at that audit and the immediately following
> post-audit remediation pass. It is preserved as historical evidence rather than
> rewritten. Several statements below describe audit-time limitations that have
> since been superseded: bounded one-shot repair for rejected structured output
> was added (§"Consolidated re-verification"), genuine live-mode browser
> screenshots were captured in `docs/evidence/live-demo/screenshots/`, and the
> 2026-12-15 engineering quality pass expanded CI to five jobs, upgraded
> dependencies, and added frontend lint/typecheck/API tests. Current status,
> commands, and verified counts live in [README.md](../README.md),
> [ENGINEERING_QUALITY_REVIEW.md](ENGINEERING_QUALITY_REVIEW.md), and
> [CI_CD.md](CI_CD.md).
>
> **Path correction:** this audit refers to `backend/app/storage.py` and
> `backend/app/postgres_repository.py`, which do not exist in the repository.
> The actual persistence modules are `backend/app/catalog.py`,
> `backend/app/persistence.py`, and `backend/app/analysis_state.py`.
>
> **Test-count note:** the audit body reports 721 passed / 66 skipped offline,
> 787 passed with integration services, and 28 frontend tests. The post-audit
> section reports 748 / 60, 808, and 28. Those are historical figures from
> 2026-12-14. The 2026-12-15 quality pass and cleanup recorded 742 passed / 66
> skipped offline, 808 passed / 0 skipped with PostgreSQL/pgvector and Redis,
> and 39 frontend tests (see [README.md](../README.md)). Do not treat the
> numbers below as current test counts.

**Audit date:** 2026-12-14  
**Repository:** `justinprabaharan/SkillBridge`  
**Branch / commit:** `main` at `b40f00454fea1201e8453b95c11c7cd5443042bf`  
**Scope:** Option 4 — Career Intelligence Assistant  
**Audit mode:** read-only code, test, evaluation, and controlled live verification. No commits, pushes, history changes, architecture changes, or code changes were made.

> **Evidence rule used in this report:** "live" means a real call reached Amazon Bedrock in `ap-southeast-2` and returned a provider response. It does not mean the model's answers are generally accurate. "Mock" means the deterministic local provider. Historical evidence from earlier dates is labeled as historical and is not presented as a re-run.

---

## Consolidated re-verification — 2026-12-14 (post-audit)

This section was added after the audit below. It records the remediation pass and
separate verdicts. The original audit text is preserved unchanged; where it says
"not produced" for live UI evidence or "0/3" for strict benchmark checks, those
statements describe the state at audit time, not the state after this pass.

**New documents:**

- [Production readiness assessment](PRODUCTION_READINESS.md) — 15-area readiness matrix, security and operational gaps, prerequisites, blockers, reproducible commands.
- [Live-mode demonstration](evidence/live-demo/README.md) — genuine screenshots with model/provider/date/scenario identification, logs, and transcript.
- [Live benchmark output](evidence/live-demo/live-benchmark-2026-12-14.json) — bounded 3-case re-run used for the evaluator analysis.
- [Live LLM reliability remediation](LIVE_RELIABILITY_REMEDIATION.md) — citation/grounding root causes, bounded repair, and before/after live results.
- [Post-fix benchmark run](evidence/live-demo/live-benchmark-2026-12-14-after-remediation.json) and [repeat](evidence/live-demo/live-benchmark-2026-12-14-repeat.json) — both 3/3 strict.
- [Live reliability verifier](evidence/live-demo/live-reliability-2026-12-14.json) — 4/4 first-try chat successes, 0 rejections.

### Verdicts by area

| Area | Verdict | Basis |
| --- | --- | --- |
| **Code completeness** | **Complete for the stated scope** | Upload → extraction/chunking → structured analysis → deterministic scoring → hybrid retrieval → grounded chat → persistence → owner isolation are all present. No architecture redesign was made. |
| **Automated test coverage** | **Strong deterministic coverage; no line/branch percentage measured** | Historical post-audit figures: 748 passed / 60 skipped offline; **808 passed** with real PostgreSQL/pgvector and Redis; 28 frontend tests; Ruff and mypy clean. 20 new regression tests across evaluation and reliability. (Superseded by the 2026-12-15 counts in README: 742/66 offline, 808/0 integration, 39 frontend.) |
| **Live API integrations** | **Verified live again on 2026-12-14** | Real Nova Lite analysis and Titan V2 embeddings through the running FastAPI app, pgvector, and Redis. Final chat verifier: 4/4 first-try successes, 0 rejections. No mock fallback; failures surface as sanitized errors. A bounded one-shot repair was added for rejected structured output. |
| **RAG quality** | **Good on small synthetic fixtures; not general quality** | 13 live embeddings; hybrid retrieval returned 2 lexical + 13 vector candidates; valid citations on citation, alignment and multi-turn questions; unsupported question abstained; conflicting evidence still answered one-sidedly. Deterministic fixture metrics unchanged. Semantic entailment not measured. |
| **Benchmark reliability** | **0/3 → 2/3 → 3/3 strict in two consecutive post-fix runs** | Evaluator taxonomy fixed exact-label brittleness; a targeted prompt rule fixed the model's phrase-literal classification (`AWS cloud experience` → `AWS`, Lambda/S3 as full evidence). Run 2 still needed the taxonomy for two phrase labels. Human review remains pending. See `LIVE_RELIABILITY_REMEDIATION.md`. |
| **Live UI demonstration** | **Complete and genuine** | 12/12 browser checks passed; screenshots for landing, upload, live analysis, cited chat, abstention, and a captured provider error. Post-capture reliability verifier: 4/4 first-try chat successes. See `evidence/live-demo/README.md`. |
| **Production readiness** | **Not production-ready** | Hosted OIDC, AWS deployment, backups, load tests, human evaluation, observability, and retry policy remain open. See `PRODUCTION_READINESS.md`. |
| **Interview readiness** | **Strong applied-AI/backend signal; no score or outcome claimed** | Real provider integration, grounding, validation, 808 integration tests, honest failure reporting, and a documented evaluation fix. Risks: live output reliability, unverified hosted auth/deployment. |

### Evaluation layers kept separate

| Layer | Result | What it does and does not measure |
| --- | --- | --- |
| **Deterministic** | Benchmark arithmetic 18/18 PASS; fake benchmark 10/10; retrieval 12 cases on a hand-authored fixture; chat 5/5 | Application logic, schema handling, scoring arithmetic, and fixture behavior. Not model accuracy. |
| **Semantic / taxonomy** | Post-fix live benchmark: 3/3 strict and 3/3 scores twice; exact labels 3/3 then 1/3, with the remainder resolved by the reviewed taxonomy; provenance and lexical support 100% | Compares live model output with fixtures under a controlled naming policy. Not general accuracy and not semantic entailment. |
| **Human** | **Pending** | Recommendation relevance, evidence semantic relevance, explanation consistency, and overall quality still require independent review. No human score is inferred. |

### Reliability observations from this pass

- During the original browser session, 6 of 8 attempted chat generations were rejected (5 `invalid_citations`, 1 `ungrounded_claim`). Root causes were identified from captured raw output: analysis chunk IDs leaked into the chat prompt as a second citation namespace, Markdown-fenced JSON was rejected as a schema error, and the repair prompt omitted the required key names.
- After the fixes, the bounded live verifier recorded **4/4 first-try successes, 0 rejections, 0 repairs**: valid citations, grounded alignment, multi-turn follow-up, and abstention all passed. Conflicting evidence remains weak and is reported as OBSERVED.
- One analysis in the earlier audit returned invalid JSON; this pass did not reproduce that, but no repair/retry policy exists.
- Screenshot `06-live-provider-error.png` preserves one of these failures deliberately; it is evidence of correct failure handling, not of success.
- The live demo used loopback development identity, not hosted authentication.

---

## 1. Bottom line

| Area | Conclusion | Basis |
| --- | --- | --- |
| **Code completeness** | **Complete for the stated Option 4 scope.** The upload → extraction/chunking → structured analysis → deterministic scoring → retrieval → grounded chat → persistence → owner isolation workflow is implemented, with deployment assets and CI. | Code inspection plus 787 passing backend tests and 28 passing frontend tests at audit time (later counts in README). |
| **Test coverage** | **Strong deterministic coverage; no line/branch coverage percentage was measured.** Offline CI passes, and the opt-in PostgreSQL/pgvector and Redis tests all passed when real services were supplied. | Audit-time counts: `721 passed, 66 skipped` offline; `787 passed, 0 skipped` with integration services; ruff, mypy, frontend build/tests pass. |
| **Live API integration** | **Verified live on 2026-12-14** for Amazon Nova Lite and Titan Text Embeddings V2, including a full live RAG pilot that passed all 9 checks. **Reliability caveat:** one earlier structured-analysis attempt in the same pilot failed with invalid JSON. | Direct provider probes, a 14-request successful RAG pilot, and a failed 5-request pilot attempt. |
| **RAG quality** | **Good evidence on small synthetic fixtures and one live synthetic pilot; not general retrieval quality.** Hybrid retrieval improved the deterministic fixture metrics and the live pilot retrieved the right AWS evidence, preserved citations, and abstained on insufficient evidence. | Deterministic retrieval evaluation, 12-case golden suite, and live pilot checks. |
| **AI quality** | **Not established as an accuracy claim.** The bounded live benchmark produced the expected application scores on 3/3 cases, but its strict automated checks passed 0/3 because the model named the requirement `AWS cloud experience` instead of the expected `AWS`. Human review fields remain pending. | Live benchmark report and output inspection. |
| **Production readiness** | **Not production-ready.** Hosted OIDC/Google flow, actual AWS deployment, load/concurrency, human quality review, and production observability are not verified. | Verified gaps below. |
| **Interview readiness** | **Strong evidence for an applied AI/backend engineering interview**, especially around real provider integration, grounding, testing discipline, failure handling, and evaluation honesty. **No guaranteed score or outcome.** | This report's evidence and the caveats listed in §11. |

**Most important finding:** the live integrations are real and work, but live structured output is not yet reliable enough to call production-grade. One live analysis attempt returned invalid JSON and was correctly rejected with a sanitized `502` rather than silently falling back to mock. The next attempt succeeded. That behavior is good failure handling, but it is also a real reliability limitation.

---

## 2. Scope, constraints, and evidence standard

- **No code changes** were made. The only repository change from this audit is this report.
- **No Git history changes** were made: no commit, push, merge, rebase, or amend.
- **Synthetic data only** was sent to AWS. No real candidate data was used. The live pilots use fictional resumes/jobs in the repository scripts or the audit's synthetic strings.
- **Cost controls were respected:**
  - RAG pilot hard ceiling: 20 provider requests per run.
  - Live benchmark ceiling: 3 invocations, 1,024 output tokens per invocation, 3,072 output tokens total, US$0.02 estimate gate, no retries.
  - Direct Nova and Titan probes were single-request checks.
  - Recorded ledger cost for the three runs in §7 is about **US$0.00171**.
- **Credentials:** the cached AWS login session was expired at the start of the audit. It was refreshed during the audit, STS then succeeded for the `skillbridge-dev` profile in `ap-southeast-2`, and the live runs below completed. No credential material, account identifier, or token is reproduced in this report.
- **Live verification level:** the full RAG pilot exercised the real FastAPI application, real PostgreSQL/pgvector database, real Bedrock Runtime calls, and real retrieval/grounding code through a FastAPI `TestClient`. It did not exercise a browser UI or a deployed network service.
- **Screenshots:** no new screenshots were captured during this audit. Existing screenshots in `docs/evidence/m4a4/screenshots/` are mock-mode evidence and remain labeled as such in `README.md`. No live-mode screenshot was claimed at audit time; the post-audit remediation pass later captured genuine live-mode screenshots in `docs/evidence/live-demo/screenshots/` (see the consolidated section above).

---

## 3. Repository, CI, and environment

### 3.1 Git and GitHub Actions

Verified with local Git and GitHub CLI:

```text
Branch:          main
HEAD:            b40f00454fea1201e8453b95c11c7cd5443042bf
origin/main:     b40f00454fea1201e8453b95c11c7cd5443042bf
Working tree:    clean before this report; only this report was added
Remote:          https://github.com/justinprabaharan/SkillBridge.git
Latest commit:   b40f004  github actions
Commit date:     2026-12-14T15:26:38Z
```

GitHub Actions run **`49321772805`** for `b40f004` completed with conclusion **`success`**:

| CI job | Result |
| --- | --- |
| `Backend (offline)` | **success** — Ruff, mypy, offline pytest, offline evaluation scripts |
| `Frontend` | **success** — `npm test`, `npm run build` |

The CI workflow does **not** run opt-in PostgreSQL/Redis integration tests or live AWS calls. Those were run locally as part of this audit.

### 3.2 Local toolchain

| Tool | Version |
| --- | --- |
| Python (repo `.venv`) | 3.13.3 |
| Node.js | 22.12.0 |
| npm | 10.9.0 |
| Docker | 29.10.1 |
| Git | 2.29.0.windows.1 |

---

## 4. Architecture and implementation evidence

### 4.1 End-to-end flow

| Stage | Implementation | Verified behavior |
| --- | --- | --- |
| Upload and extraction | `backend/app/ingestion.py`, `backend/app/main.py` | PDF, DOCX, and UTF-8 TXT extraction, normalization, structure-aware chunking, file/size validation |
| Structured analysis | `backend/app/analysis.py`, `backend/app/prompts.py`, `backend/app/providers.py` | Schema-constrained JSON, evidence quote/offset validation against selected resume chunks, rejection of unsupported requirements/evidence |
| Deterministic scoring | `backend/app/scoring.py` | Weighted full/partial/missing scoring in Python, not model-supplied scores |
| Retention and selection | `backend/app/main.py`, memory and PostgreSQL repositories | One resume, multiple retained jobs, re-analysis, owner-scoped delete |
| Retrieval | `backend/app/retrieval.py` | BM25 lexical retrieval; optional hybrid BM25 + pgvector cosine retrieval fused with Reciprocal Rank Fusion; scoped to the selected resume/job |
| Grounded chat | `backend/app/chat.py` | Source-scoped evidence, structured claims, citation membership checks, deterministic absence verification, abstention |
| Persistence | `backend/app/catalog.py`, `backend/app/persistence.py`, `backend/app/analysis_state.py`, migrations | In-memory default; opt-in PostgreSQL/pgvector persistence for documents, chunks, embeddings, analyses, revisions |
| Auth and isolation | `backend/app/auth.py`, `backend/app/identity.py`, `backend/app/main.py` | Loopback-only development identity outside production; OIDC/JWT/JWKS verification path; owner-scoped routes and SQL |
| Rate limiting | `backend/app/ratelimit.py` | In-memory and Redis-backed limiter paths |
| Frontend | `frontend/src/` | Upload, analysis, evidence/gap review, chat, delete confirmation, error states; OIDC Authorization Code + PKCE code path |
| Operations assets | `docker-compose.yml`, `deploy/aws/` | Compose stack and AWS deployment scripts are implemented assets, not verified deployments |

### 4.2 Bedrock Runtime Converse provider (Nova Lite)

`backend/app/providers.py` implements the live analysis/chat provider using `boto3` Bedrock Runtime **`converse`**:

- Model used in live runs: **`amazon.nova-lite-v1:0`**
- Region used in live runs: **`ap-southeast-2`**
- **One SDK attempt** per call; no hidden retry loop.
- Configured timeout and output-token cap; temperature defaults to `0`.
- Returns text, model ID, input/output token usage, stop reason, latency, HTTP status, and request ID where available.
- Rejects empty/unknown/incomplete responses.
- Maps AWS/client failures to sanitized `ProviderError` messages; no silent fallback to the mock provider.
- Logs correlated metadata (request ID, model ID, outcome, latency) without logging prompt or document text.

### 4.3 Titan Text Embeddings V2 provider

`backend/app/embeddings.py` uses **`amazon.titan-embed-text-v2:0`** via Bedrock Runtime `invoke_model`:

- Dimensions supported: 256, 512, 1024; live verification used **1024**.
- Normalization enabled (`normalize=true`); live vectors were unit length.
- One attempt, response validation, safe error mapping, and no mock fallback.
- `backend/app/embedding_service.py` batches upload-time chunk embeddings with a default maximum of 20 chunks per operation, reuses compatible embeddings, and persists indexing status for owner-scoped retry.
- Live embedding execution is disabled by default and must be enabled explicitly or via the bounded pilot script.

### 4.4 Retrieval and grounding design

- **Lexical mode** is the default BM25 path.
- **Hybrid mode** requires `DOCUMENT_STORE=postgres`, live embeddings enabled, and pgvector storage.
- Hybrid mode fuses lexical and vector candidates with RRF. Lexical candidates remain eligible; vector-only candidates are admitted below the calibrated cosine-distance ceiling of **`0.75`**.
- Retrieval is scoped to the two selected documents.
- Absence claims are checked against the complete selected document; a retrieval miss never proves absence.
- Chat answers use structured claims and must cite chunk IDs that are present in retrieved evidence.
- Citation validation proves **membership**, not semantic entailment. Human review is still required for correctness judgments.
- Both documents are treated as untrusted data, not instructions. Prompt-injection resistance is **not** measured by this audit.

---

## 5. Integration classification matrix

| Capability | Classification | Evidence / limitation |
| --- | --- | --- |
| Amazon Nova Lite structured analysis | **Live verified 2026-12-14** | Direct probe passed; RAG pilot analysis passed on second attempt. One first pilot attempt returned invalid JSON. |
| Amazon Nova Lite grounded chat | **Live verified 2026-12-14** | RAG pilot produced grounded answers, valid source attribution, abstention, and repeat-stable retrieval/generation for the tested questions. |
| Titan Text Embeddings V2 | **Live verified 2026-12-14** | Direct probe returned a 1024-dimensional unit vector; pilot stored 4 live embeddings. |
| PostgreSQL/pgvector persistence and hybrid retrieval | **Live verified in the RAG pilot; integration tested locally** | Real `pgvector/pgvector:0.8.7-pg17-trixie` containers on 5434/5435; 787 backend tests passed with integrations enabled. |
| Redis rate limiting | **Integration verified locally** | Real `redis:7-alpine` on 6379; all opt-in tests passed. Not load-tested. |
| Mock provider and mock mode | **Verified** | TestClient smoke run: health/ready 200, uploads 7/6/3 chunks, analysis mode `mock`, score `null`, chat 0 citations with 2 evidence items, delete 204. |
| Grounded retrieval and chat rules | **Verified offline and in live pilot** | Structured chat contracts, citations, absence checks, abstention; live pilot 9/9 checks on synthetic data. |
| OIDC/JWKS backend verification | **Implemented and unit-tested; not live-verified** | Tested against mock JWKS only; no hosted identity provider was exercised. |
| Frontend OIDC Authorization Code + PKCE | **Implemented and unit-tested; not live-verified** | No hosted OIDC/Google tenant or real-user login was run. |
| Google OAuth / hosted IdP | **Not verified** | Do not claim as live or tested end-to-end. |
| Docker Compose stack and AWS deployment assets | **Implemented; not deployed or verified end-to-end** | No AWS provisioning, CloudFormation/EC2/CloudFront deployment, TLS stack, or load test was run. |
| CI pipeline | **Verified** | Run `49321772805` succeeded for `b40f004`. |
| Genuine live-mode UI screenshots | **Produced in the post-audit pass (2026-12-14)** | Six genuine live-mode screenshots and logs are in `docs/evidence/live-demo/screenshots/` and `docs/evidence/live-demo/README.md`; existing mock-mode screenshots remain labeled as mock. |

---

## 6. Automated test, lint, type, and build evidence

### 6.1 Backend

| Check | Command | Result |
| --- | --- | --- |
| Offline pytest | `python -m pytest -q -rs` from `backend` | **721 passed, 66 skipped, 6 warnings** in 30.01s local; CI: **721 passed, 66 skipped** in 7.90s (audit-time figure; see README for current count) |
| Full pytest with integration services | Same command with PostgreSQL/Redis env vars | **787 passed, 0 skipped, 0 failed, 6 warnings** in 56.03s (audit-time figure) |
| Ruff | `python -m ruff check .` | **All checks passed!** |
| mypy | `python -m mypy app` | **Success: no issues found in 25 source files** |

The 66 skipped offline tests are the opt-in PostgreSQL/pgvector and Redis tests. They all ran and passed against real containers on 5434/5435/6379. `787 = 721 + 66`; no tests are double-counted. The 6 warnings are dependency/environment deprecation warnings, not failures.

**No line/branch coverage tool was run**, so no coverage percentage is claimed.

### 6.2 Frontend

| Check | Command | Result |
| --- | --- | --- |
| Tests | `npm.cmd test` | **28 passed, 0 failed, 0 skipped** at audit time (39 after the 2026-12-15 UI test additions) |
| Production build | `npm.cmd run build` (`tsc -b && vite build`) | **Success**; 30 modules transformed; built in 2.75s local; CI built in 1.05s |

### 6.3 Deterministic evaluation scripts

These are evaluation cases, not pytest tests; they are reported separately and are not added to the test counts.

| Evaluation | Result |
| --- | --- |
| `python -m scripts.evaluate_benchmark --mode fake` | **10/10 cases passed**; score agreement **8/8**; classification agreement **12/12**; provenance agreement **12/12** |
| `python -m scripts.evaluate_retrieval` | **12 cases, 7 scored**; authoritative retrieval metrics below |
| `python -m scripts.evaluate_chat` | **5/5 passed** |

Retrieval metrics on the hand-authored synthetic fixture:

| Mode | Recall@3 | Precision@3 | MRR | Hit rate |
| --- | --- | --- | --- | --- |
| Lexical BM25 | 0.7143 | 0.7143 | 0.8571 | 0.8571 |
| Vector only | 1.0000 | 0.5476 | 0.9048 | 1.0000 |
| Hybrid | 1.0000 | 0.7857 | 1.0000 | 1.0000 |

Additional retrieval checks: source attribution **1.0**, insufficient-evidence cases correct **12/12**, forbidden chunks returned **0**, duplicate chunks returned **0**, unsupported-query evidence exposure rate **0.2** (known lexical-overlap exposure). The vectors in the fixture are hand-assigned synthetic topic vectors, not real Titan embeddings, so these metrics validate implementation behavior on a small fixture, not general retrieval quality.

The fake benchmark uses canned provider responses. It tests schema validation, scoring, evidence resolution, and rejection handling. It is **not** evidence of live model accuracy.

---

## 7. Controlled live verification (2026-12-14)

All live calls used synthetic text, the `skillbridge-dev` AWS profile, `ap-southeast-2`, and the model IDs below. No result below is derived from mock mode.

### 7.1 Direct Nova Lite probe

| Field | Result |
| --- | --- |
| Model | `amazon.nova-lite-v1:0` |
| HTTP/provider result | **200 / success** |
| Input tokens | 19 |
| Output tokens | 2 |
| Stop reason | `end_turn` |
| Latency | 2,080 ms |
| Output | `OK` (as requested by the synthetic probe) |
| Attempts | 1 |

### 7.2 Direct Titan embeddings probe

Command:

```powershell
python -m scripts.verify_bedrock_embeddings --execute-live --confirmation I_APPROVE_ONE_SYNTHETIC_TITAN_EMBEDDING_CALL
```

| Field | Result |
| --- | --- |
| Model | `amazon.titan-embed-text-v2:0` |
| Dimensions | 1024 |
| Input tokens | 18 |
| Latency | 2,168 ms |
| Vector L2 norm | 1.0 |
| Requests / retries | 1 / 0 |

### 7.3 RAG pilot — attempt 1 (failed at structured analysis)

Command used the dedicated RAG database on port 5435 and `--execute-live`. The request ceiling was 20; 5 requests were made before the pilot stopped.

| Field | Result |
| --- | --- |
| Provider requests | 5 (4 Titan embeddings + 1 Nova generation), all successful at provider level |
| Analysis HTTP status | **502** |
| Analysis failure | `invalid_json`; stop reason `end_turn`; 548 output tokens; 1,887 response characters; no truncation stop reason |
| API behavior | Sanitized `502`; no mock fallback |
| Recorded estimated cost | US$0.000275 |
| Pilot checks | Only `insufficient_answer_states_not_evidenced` was vacuously true because chat did not run; all substantive checks false |

This is a genuine reliability observation: at temperature `0`, Nova returned malformed JSON in this attempt. The application rejected it safely, but the user would have seen a failed analysis.

### 7.4 RAG pilot — attempt 2 (passed)

A second controlled run of `scripts.run_rag_pilot --execute-live` completed within the same 20-request ceiling.

| Field | Result |
| --- | --- |
| Provider requests | **14 / 20 ceiling** |
| Successes / failures | **14 / 0** |
| Request composition | 4 document embeddings, 1 structured analysis, 5 query embeddings, 4 grounded generations (the insufficient-evidence question abstained before generation) |
| Analysis HTTP status | **200** |
| Stored embeddings | **4** |
| Input tokens | 11,532 |
| Output tokens | 995 |
| Recorded estimated cost | **US$0.000971** |
| Total elapsed | 39.5s |

All 9 pilot checks were **true**:

| Check | Result |
| --- | --- |
| `structured_analysis_valid` | true |
| `relevant_evidence_retrieved` | true |
| `grounded_answer_returned` | true |
| `source_attribution_resume_fastapi_chunk` | true |
| `semantic_paraphrase_evidence_retrieved` | true |
| `insufficient_answer_states_not_evidenced` | true |
| `repeat_retrieval_identical` | true |
| `repeat_generation_identical` | true |
| `relevant_answer_citations_valid` | true |

Question-level observations from the synthetic pilot:

- **Grounded relevant:** answered with the resume's AWS EC2/S3 passage; hybrid retrieval reported 2 lexical and 4 vector candidates, `relevance_status=relevant`, and valid citation.
- **Semantic paraphrase:** "Does the candidate have cloud infrastructure experience?" retrieved and cited the AWS passage even though the wording differs; hybrid retrieval reported 1 lexical and 4 vector candidates.
- **Insufficient evidence:** quantum-chemistry question returned "Retrieved passages could not be verified as relevant, so I cannot answer reliably." with no evidence/citations; `relevance_status=uncertain`.
- **Source attribution:** returned the FastAPI resume sentence with a valid citation to the resume chunk.
- **Repeat stability:** the repeated semantic question returned the same answer, citations, and retrieval signature in this run.

The successful pilot therefore verifies real Titan embeddings, real Nova structured analysis, real PostgreSQL/pgvector hybrid retrieval, grounded chat, citation validation, abstention, and repeat stability on a small synthetic fixture. It does not establish broad accuracy or entailment.

### 7.5 Bounded live benchmark (3 synthetic cases)

Command used the documented approval and cost-risk gates:

```powershell
python -m scripts.evaluate_benchmark `
  --mode bedrock --execute-live `
  --confirmation APPROVE_BEDROCK_PILOT `
  --cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK `
  --approved-model-id amazon.nova-lite-v1:0 `
  --approved-region ap-southeast-2
```

| Field | Result |
| --- | --- |
| Cases executed | **3 / 3** |
| Provider invocations attempted / completed | **3 / 3**; 0 failures |
| Model / region | `amazon.nova-lite-v1:0` / `ap-southeast-2` |
| Input / output tokens | 4,745 / 647 |
| Actual cost | **US$0.000461979** |
| Budget enforcement | `WITHIN_BUDGET` |
| Application score accuracy | **3/3** (actual scores 100, 0, 50 matched expected 100, 0, 50) |
| Strict automated case checks | **0/3 passed** |
| Strict classification agreement | **0/3** |
| Strict evidence provenance | **0/2 expected non-missing evidence items resolved** |
| Human review fields | `PENDING_INDEPENDENT_HUMAN_REVIEW` |

**Why strict checks failed while scores matched:** in all three cases the model returned the requirement name **`AWS cloud experience`** with classifications `full`, `missing`, and `partial` respectively. The expected fixture requirement name is **`AWS`**. The checker keys requirements by exact normalized skill name, so it treated the expected `AWS` requirement as omitted, counted the returned requirement as unexpected, and did not attribute evidence to the expected key. The underlying scores still matched (100/0/50) because scoring used the returned requirement.

This is a real finding on two levels:

1. **Model instruction-following issue:** the prompt asks for concise technology names; `AWS` would be the canonical technology name here, while `AWS cloud experience` is a phrase from the job description.
2. **Evaluation-harness strictness:** exact name equality currently turns a naming difference into a complete classification/provenance failure, even when the semantic classification and score align.

The benchmark is correctly reporting the strict result; it should not be described as "passing". At the same time, the automatic 0/3 result should not be overstated as proof that all three classifications were semantically wrong. The outputs need human review and either better model normalization or a documented canonicalization policy.

### 7.6 Failure-path behavior

With deliberately invalid AWS credentials and no `AWS_PROFILE`, the live-mode API path returned:

```json
{
  "upload_resume": 200,
  "upload_job": 200,
  "analysis_status": 502,
  "analysis_detail": "Analysis provider failed.",
  "falls_back_to_mock": false
}
```

The sanitized server-side cause was: `Analysis provider failed: AWS authentication failed; check the configured credentials.` The response did not expose credential or SDK details, did not retry in a loop, and did not fall back to mock mode. This is good failure containment for a live provider failure, though a production system would still need retry/UX/observability policy around such failures.

### 7.7 Cost summary

| Live run | Requests | Recorded estimated cost |
| --- | --- | --- |
| RAG pilot attempt 1 (failed analysis) | 5 | US$0.000275 |
| RAG pilot attempt 2 (passed) | 14 | US$0.000971 |
| Live benchmark | 3 | US$0.000461979 |
| **Total recorded** | **22** | **≈ US$0.001708** |

The direct Nova/Titan probes used only a handful of tokens and are not separately included in this ledger total. All runs stayed within their configured request ceilings and budgets.

---

## 8. Analysis of live AI quality and reliability

### 8.1 What is demonstrated

- Nova Lite and Titan are genuinely called; they are not mocked.
- Structured output validation, evidence resolution, scoring, grounding, citations, and abstention are implemented in application code and exercised in the live pilot.
- Live Titan embeddings and real pgvector hybrid retrieval work together.
- Failure responses are sanitized, no fake score is produced, and there is no mock fallback.
- The application preserves a transparent alignment score computed in Python rather than trusting a model-supplied score.

### 8.2 What is not demonstrated

- **General classification accuracy:** the live benchmark has only three synthetic cases, and the strict name match failed.
- **General retrieval quality:** the deterministic metrics use hand-assigned vectors; the live RAG pilot uses a tiny 4-chunk synthetic corpus.
- **Semantic entailment:** citation membership checks are not a proof that a cited passage actually supports every claim.
- **Prompt-injection resistance:** prompt framing is tested with fixed responses, not measured adversarially against a live model.
- **Recommendation quality:** the live benchmark explicitly leaves recommendation relevance, evidence relevance, explanation consistency, and recommendation quality pending independent human review.
- **Structured-output reliability:** one of two live analysis attempts failed with invalid JSON despite `temperature=0` and `end_turn`. At audit time the design rejected it rather than retrying; the post-audit remediation pass added one bounded repair attempt (see [LIVE_RELIABILITY_REMEDIATION.md](LIVE_RELIABILITY_REMEDIATION.md)), but the repair path was not live-triggered for analysis and provider reliability remains a production concern.
- **Consistency across repeated analyses:** not included in the initial bounded benchmark; the historical ledger and current pilot have different repeat-generation observations, reinforcing that provider output is not guaranteed deterministic.
- **Live UI behavior:** the live path was exercised at the API/application layer, not in a browser.

### 8.3 Historical versus current evidence

The repository contains historical live evidence dated 2026-12-10 in `docs/evidence/rag-pilot-ledger.json`, `docs/evidence/vector-threshold-calibration.json`, and related evaluation docs. Those files were reviewed as historical evidence and were not treated as current runs. The 2026-12-14 verification in this report is separate and is the basis for the current live status.

The existing calibrated vector ceiling of `0.75` was used in the current successful pilot; the calibration sweep itself was not re-run during this audit.

---

## 9. Security, isolation, and data handling

Verified in code and tests:

- **Owner-scoped access:** routes derive the owner from the authenticated identity or loopback development identity, and cross-owner document/analysis/chat access is rejected with non-enumerating `404` behavior in tests.
- **Development identity:** `X-Development-User` is accepted only in development/test, only over loopback, and only with forwarding headers absent. It is spoofable and is **not authentication**. Production validation requires it to be disabled.
- **OIDC/JWT verification:** signature/JWKS, issuer, audience/client, expiry/not-before/issued-at, token type, and provider-specific checks are implemented and unit-tested against mock keys.
- **Hosted identity provider:** not exercised. Cognito/Google/hosted OIDC and real-user authorization must not be claimed as live-verified.
- **Production fail-closed validation:** `ENVIRONMENT=production` rejects startup unless a live provider, PostgreSQL, Redis, HTTPS OIDC configuration, HTTPS CORS allowlist, positive rate limits, and disabled development identity are configured.
- **Untrusted model output:** Pydantic validation rejects malformed, unknown, duplicate, or ungrounded output; provider errors are sanitized; the API does not leak SDK/credential details.
- **Logging:** provider logs include request ID, model ID, outcome, latency, and token metadata; prompt/document text is not logged in the failure observed.
- **Data transmission:** live mode sends extracted document text or retrieved excerpts to AWS Bedrock and can incur charges. Only synthetic data was used here.

Remaining security limitations:

- No hosted OIDC, real-user, penetration, or compliance test was run.
- Prompt-injection resistance is not measured against a live model.
- Citation membership validation is not semantic entailment.
- No production deployment/network/TLS verification was performed.
- Development identity remains a development-only mechanism and must never be exposed remotely; the README already documents the loopback limitation.

---

## 10. Production readiness assessment

**Verdict: not production-ready.** The repository is a strong, inspectable engineering prototype with real provider integration, but the following gaps are material.

| Gap | Severity | Explanation |
| --- | --- | --- |
| Hosted OIDC/Google OAuth not verified | High | Auth primitives are unit-tested, but no real identity provider, browser PKCE flow, token rotation, or real-user access path was exercised. |
| AWS deployment assets not deployed/verified | High | Compose and AWS scripts exist, but provisioning, TLS, migrations in deployment, health checks, and rollback were not run. |
| Intermittent structured-output validity | High | One of two live analysis attempts returned invalid JSON (`end_turn`, not truncation). At audit time behavior was sanitized `502` with no retry/repair path; a bounded one-shot repair was added in the post-audit remediation pass (see [LIVE_RELIABILITY_REMEDIATION.md](LIVE_RELIABILITY_REMEDIATION.md)), with residual provider nondeterminism still unmeasured. |
| Human quality evaluation absent | High | Live classification/recommendation/evidence relevance has not been independently reviewed; the benchmark's human-review fields are pending. |
| No realistic load, soak, or concurrency test | High | Synchronous analysis and per-chunk embedding requests can be slow; timeouts and quota behavior at scale are unmeasured. |
| Synchronous embedding and analysis | Medium | No queue/worker/background job; upload-time embedding is one provider request per chunk; analysis blocks the request. |
| Exact pgvector scans / no ANN index | Medium | Suitable for small data, but not validated for large filtered collections. |
| Observability gaps | Medium | Request IDs and structured logs exist, but no metrics, tracing, dashboards, alerting, or cost attribution. |
| Cost/quota controls only demonstrated at pilot scale | Medium | Bounded scripts enforce tiny ceilings, but there is no production budget guard or per-tenant cost limiting. |
| No penetration test/compliance certification | Medium | Expected for an assignment project; do not claim enterprise readiness. |
| No genuine live-mode UI screenshot | Low / evidence gap | API-level live verification passed; browser/UI live capture was not produced. Existing screenshots remain mock-only. |

What would materially change this verdict:

1. Configure and verify a hosted OIDC/Cognito/Google flow end-to-end.
2. Deploy the Compose/AWS stack with TLS, secrets management, migrations, and health/readiness verification.
3. Add bounded retry/repair or a stricter valid-JSON strategy for live structured output, then measure failure rates over a larger synthetic set.
4. Run a human-labeled evaluation for classification, evidence relevance, recommendation quality, grounding, and prompt-injection resistance.
5. Add load/concurrency tests, an async queue for embeddings/analysis, and ANN indexing as data grows.
6. Add metrics, tracing, dashboards, alerts, and cost attribution.

---

## 11. Interview readiness assessment

### 11.1 Strengths to discuss

- **Real AI integration, not a wrapper claim:** both Nova Lite and Titan were called successfully, with model IDs, region, token counts, latencies, request caps, and cost ledgers documented.
- **End-to-end RAG reasoning:** hybrid retrieval, pgvector persistence, RRF fusion, calibrated vector gate, citation validation, and abstention are implemented and tested.
- **Honest failure handling:** validation failures return sanitized `502` errors; there is no silent mock fallback; mock mode is explicitly labeled as non-AI.
- **Testing discipline:** 787 backend tests including real PostgreSQL/pgvector and Redis, 28 frontend tests, lint/type checks, CI, and deterministic evaluation scripts (audit-time counts; later counts in README).
- **Evaluation honesty:** deterministic fake evaluations are separated from live runs, and human-review fields are left pending rather than filled with invented scores.
- **Security awareness:** owner-scoped data access, JWT/JWKS verification, production fail-closed validation, loopback-only development identity, rate limiting, and secret-safe logging.
- **Good debugging narrative:** the audit itself surfaced a real reliability defect (invalid JSON on one live attempt) and an evaluation-harness strictness issue (`AWS cloud experience` vs `AWS`). Being able to explain both is stronger than claiming everything passed.

### 11.2 Likely interview probes and truthful answers

| Likely question | Truthful answer |
| --- | --- |
| "Did you really call Bedrock?" | Yes. Cite the 2026-12-14 direct Nova/Titan probes and the 14-request RAG pilot; mention the exact model IDs, region, token counts, and cost. |
| "Did the live model work reliably?" | Mostly, but not perfectly. One analysis attempt returned invalid JSON and the API correctly returned `502`; the next attempt passed all 9 pilot checks. That is why validation and bounded retry/repair would be next. |
| "What do your evaluation numbers mean?" | The fake 10/10 verifies application logic with canned outputs. The retrieval metrics are on a small hand-assigned fixture. The live benchmark matched scores 3/3 but failed strict requirement-name checks 0/3; human quality review is still pending. |
| "How do you prevent hallucinated citations?" | Evidence must resolve to selected resume/job chunks, quotes/offsets are validated, chat claims must cite retrieved IDs, absence claims use deterministic full-document search, and insufficient evidence triggers abstention. Still, membership is not semantic entailment. |
| "Is it production-ready?" | No. Hosted auth, deployment, load testing, human evaluation, structured-output reliability, and observability remain open. |
| "Why no live screenshot?" | During this audit the live verification was API-level through the real FastAPI app, Postgres, and Bedrock; no browser automation was run then, and none was fabricated. The post-audit remediation pass subsequently captured genuine live-mode browser screenshots in `docs/evidence/live-demo/screenshots/` (2026-12-14, synthetic data). |

### 11.3 Overall interview position

**No numeric score or guaranteed outcome is assigned.** On the evidence in this repository, the strongest interview signal is applied AI/backend engineering judgment: real provider integration, careful schema/evidence validation, grounded retrieval, comprehensive automated tests, and candid reporting of failures and unverified areas. The main risks in screening are questions about live model reliability, the strict live benchmark result, unverified hosted auth/deployment, and production hardening. A candidate who can explain those limitations and the concrete next steps is better positioned than one who claims an unqualified production-ready AI product.

---

## 12. Reproducible commands

Run backend commands from `backend` using the repository virtual environment. Run frontend commands from `frontend`.

### 12.1 Repository and CI checks

```powershell
git status --short
git rev-parse HEAD
git rev-parse origin/main
gh run view 49321772805
```

### 12.2 Backend offline checks

```powershell
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m ruff check .
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m mypy app
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m pytest -q -rs
```

### 12.3 Backend with PostgreSQL/pgvector and Redis integration services

Start dedicated test services on ports 5434, 5435, and 6379, then set environment variables (use your own test credentials; do not commit them):

```powershell
$env:POSTGRES_INTEGRATION_TEST_ENABLED = "true"
$env:POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS = "true"
$env:POSTGRES_INTEGRATION_TEST_DATABASE_URL = "postgresql+psycopg://<user>:<password>@127.0.0.1:5434/skillbridge_test"
$env:REDIS_INTEGRATION_TEST_URL = "redis://127.0.0.1:6379/15"
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m pytest -q -rs
```

Expected full result at audit time: `787 passed, 6 warnings` (historical; current counts in README).

### 12.4 Frontend checks

```powershell
npm.cmd test
npm.cmd run build
```

### 12.5 Deterministic evaluation scripts

```powershell
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m scripts.evaluate_benchmark --mode fake
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m scripts.evaluate_retrieval
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m scripts.evaluate_chat
```

### 12.6 Live probes and bounded pilots

These commands make real AWS calls. Use only with authorized credentials, synthetic data, and an approved budget decision.

```powershell
$env:AWS_PROFILE = "skillbridge-dev"
$env:AWS_REGION = "ap-southeast-2"
$env:LLM_PROVIDER = "bedrock"
$env:BEDROCK_MODEL_ID = "amazon.nova-lite-v1:0"
$env:EMBEDDING_MODEL_ID = "amazon.titan-embed-text-v2:0"
$env:EMBEDDING_DIMENSIONS = "1024"
```

Direct Nova Lite probe:

```powershell
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -c @"
from app.config import Settings
from app.providers import BedrockProvider
settings = Settings(llm_provider='bedrock', aws_region='ap-southeast-2', bedrock_model_id='amazon.nova-lite-v1:0', bedrock_max_output_tokens=64, bedrock_temperature=0)
result = BedrockProvider(settings).generate('Return only the single word OK.', 'Synthetic verification only.')
print(result.model_id, result.input_tokens, result.output_tokens, result.stop_reason, result.latency_ms, repr(result.text))
"@
```

Direct Titan probe:

```powershell
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m scripts.verify_bedrock_embeddings `
  --execute-live --confirmation I_APPROVE_ONE_SYNTHETIC_TITAN_EMBEDDING_CALL
```

Bounded RAG pilot (dedicated database at `127.0.0.1:5435/skillbridge_rag_test` required):

```powershell
$env:POSTGRES_INTEGRATION_TEST_DATABASE_URL = "postgresql+psycopg://<user>:<password>@127.0.0.1:5435/skillbridge_rag_test"
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m scripts.run_rag_pilot --execute-live --ledger "$env:TEMP\sb-live-rag-pilot.json"
```

Bounded live benchmark:

```powershell
J:\Project\Logistics\Repo\SkillBridge\.venv\Scripts\python.exe -m scripts.evaluate_benchmark `
  --mode bedrock --execute-live `
  --confirmation APPROVE_BEDROCK_PILOT `
  --cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK `
  --approved-model-id amazon.nova-lite-v1:0 `
  --approved-region ap-southeast-2 `
  --output "$env:TEMP\sb-live-benchmark.json"
```

---

## 13. Evidence index

Existing repository evidence reviewed:

- `README.md` — capability table, mock/live distinctions, security, limitations, screenshot labeling, deployment caveats.
- `docs/evaluation.md` — deterministic/live evaluation separation and historical 2026-12-10 results.
- `docs/rag.md` — hybrid retrieval and grounding design and status.
- `docs/embedding-orchestration.md` — live embedding controls and retry/status behavior.
- `docs/evidence/rag-pilot-ledger.json` — historical 2026-12-10 bounded live pilot ledger.
- `docs/evidence/vector-threshold-calibration.json` — historical Titan threshold calibration.
- `docs/evidence/chat-evaluation.log`, `docs/evidence/retrieval-evaluation-after-fix.log` — deterministic history.
- `docs/evidence/m4a4/` — mock-mode browser journey evidence and screenshots.
- `.github/workflows/ci.yml` — offline backend/frontend CI gates at audit time (expanded on 2026-12-15 to five jobs including PostgreSQL/Redis integration, Docker smoke tests, dependency audits, and gitleaks; see `docs/CI_CD.md`).

Evidence added by the post-audit remediation pass:

- [docs/PRODUCTION_READINESS.md](PRODUCTION_READINESS.md) — production readiness matrix and blockers.
- [docs/evidence/live-demo/README.md](evidence/live-demo/README.md) — genuine live-mode screenshots, logs, and reproduction steps.
- [docs/evidence/live-demo/live-benchmark-2026-12-14.json](evidence/live-demo/live-benchmark-2026-12-14.json) — bounded live benchmark re-run.
- `backend/scripts/skill_taxonomy.py` and `backend/tests/test_evaluate_benchmark.py` — reviewable alias taxonomy and 7 regression tests.

Evidence produced by this audit (reported inline above):

- Git and GitHub Actions verification for `b40f004` / run `49321772805`.
- Local full integration test run: `787 passed` (audit-time figure).
- Frontend: `28 passed` at audit time, production build success.
- Deterministic evaluation outputs: fake benchmark 10/10, retrieval metrics, chat 5/5.
- Live direct Nova and Titan results.
- Two bounded RAG pilot runs (one invalid-JSON failure, one 14/14 success with 9/9 checks).
- Bounded live benchmark (3/3 executed, scores 3/3, strict automated checks 0/3 due to requirement-name mismatch).
- Invalid-credential failure-path probe (`502`, sanitized detail, no mock fallback).

---

## 14. Audit limitations

- Results are specific to 2026-12-14, repository commit `b40f004`, the `skillbridge-dev` profile, `ap-southeast-2`, and the configured model IDs. Provider behavior can change.
- Synthetic samples are small and not representative of real resumes/jobs. No real candidate data was used.
- Human evaluation was not performed; no subjective quality scores are inferred from deterministic checks.
- The successful live RAG pilot used a 4-chunk synthetic corpus and five questions; it is integration and behavior evidence, not a benchmark of general RAG accuracy.
- The deterministic retrieval fixture uses hand-assigned vectors, not live embeddings.
- No browser UI session was run in live mode during this audit; genuine live-mode screenshots were created later in the post-audit remediation pass (`docs/evidence/live-demo/screenshots/`).
- No hosted identity provider, AWS deployment, load test, security penetration test, or production cost/quota test was run.
- Existing historical documents were not rewritten. Some `README.md` status lines describe an earlier documentation pass and therefore do not mention the 2026-12-14 re-verification reported here.
