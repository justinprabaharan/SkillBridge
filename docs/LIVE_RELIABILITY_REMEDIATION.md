# Live LLM Reliability Remediation

**Date:** 2026-12-14  
**Revision:** `b40f00454fea1201e8453b95c11c7cd5443042bf` plus the uncommitted
changes listed in §4  
**Models:** Amazon Nova Lite `amazon.nova-lite-v1:0` (generation),
Amazon Titan Text Embeddings V2 `amazon.titan-embed-text-v2:0` (retrieval), region
`ap-southeast-2`  
**Scope:** citation failures, ungrounded claims, bounded repair, and the remaining
benchmark failure. No validation threshold, evidence rule, deterministic score, or
security control was weakened. No mock fallback was added.

---

## 1. Baseline (before this pass)

| Metric | Baseline |
| --- | --- |
| Live browser session chat generations | 8 attempted, 2 succeeded, **6 rejected** (5 `invalid_citations`, 1 `ungrounded_claim`) |
| Live benchmark strict checks | **0/3** before the taxonomy fix, **2/3** after it |
| Remaining benchmark case | `aws-services-professional`: expected `full`/100, actual `partial`/50 |
| Backend tests | 794 passed with PostgreSQL/pgvector and Redis |

The baseline failures were reproducible in the chat path but not deterministic:
the same question sometimes succeeded. The diagnosis below is based on captured
raw synthetic model output, not on guessing from HTTP status codes.

---

## 2. Exact root causes

### RC-1 — Two chunk-ID namespaces in the chat prompt (`invalid_citations`)

`build_chat_prompt` sent `validated_analysis` verbatim, including each
requirement's `evidence_source.chunk_id`. Those are analysis-time resume chunk IDs,
not necessarily the chunks returned by retrieval. The chat prompt therefore
contained two ID namespaces:

- `retrieved_evidence[*].chunk_id` — the only valid citation targets;
- `validated_analysis.requirements[*].evidence_source.chunk_id` — metadata that
  looked citable but could point at a chunk absent from the retrieved set.

The model occasionally cited the analysis chunk ID, which the server correctly
rejected as an unavailable citation. Diagnosis output shows analysis IDs and
retrieved IDs listed separately, with the analysis set often larger and only
partially overlapping retrieval.

**Fix:** the chat prompt now removes `evidence_source` from the analysis payload
(`_analysis_payload` in `app/prompts.py`), and the system prompt states that only
IDs present verbatim in `retrieved_evidence` are citable.

### RC-2 — Markdown-fenced JSON (`invalid_schema`)

A captured live response was a valid claim object wrapped in a Markdown fence:

````
```json
{ "insufficient_evidence": false, "claims": [...] }
```
````

Strict `model_validate_json` rejected the fence before any citation check, producing
a `502` with no citation diagnosis. The prompt already bans Markdown, so this is a
model instruction-following failure; the validator had no presentation tolerance.

**Fix:** `app/chat.py` unwraps exactly one complete Markdown JSON fence and re-validates.
Partial fences, surrounding prose, and any fenced payload that fails citation,
scope, anchor, or absence checks are still rejected. This removes presentation
noise, not validation.

### RC-3 — Repair call did not restate the response schema

The first live repair attempt returned the wrong key names
(`claim`, `evidence`, `source_chunk_id` instead of `text`, `anchor`,
`source_chunk_ids`) and failed `invalid_schema`. The repair system prompt said
“required shape” but never showed the keys.

**Fix:** `CHAT_REPAIR_SYSTEM_PROMPT` now contains the exact JSON shape, names the
four required keys, requires `source_chunk_ids` to be a list, and forbids Markdown.

### RC-4 — Anchors copied from model memory (`ungrounded_claim`)

The model produced a claim whose anchor was not present in the cited chunk. The
existing validation correctly rejected it. The prompt required a verbatim anchor
but did not offer a safe fallback; the model preferred answering over abstaining.

**Fix:** the system prompt now says that if no retrieved excerpt contains a verbatim
anchor, the model must set `insufficient_evidence` to true and return no claims.
The validation gate itself is unchanged.

### RC-5 — Benchmark classification: prompt ambiguity plus model reasoning error

Captured explanation from the failing case:

> “The resume mentions using AWS Lambda and S3, but does not explicitly state
> 'AWS cloud experience'.”

The model copied the job phrase as the requirement label and then required the
resume to repeat that exact phrase. The resume passage
“Professional experience: Built services using AWS Lambda and S3.” directly
demonstrates AWS experience, so the expected `full` classification is correct.
This was **not** an evaluator defect and **not** a fixture mismatch.

**Fix:** the analysis prompt now states that a requirement is classified from
direct evidence of the named technology, that the resume need not repeat the job
phrase, that “AWS cloud experience” must be named `AWS`, and that named AWS
services such as Lambda or S3 fully demonstrate it. The fixture was not changed;
a regression test now guards its `full`/100 expectation.

### Remaining finding — conflicting evidence is not resolved well

With a synthetic resume containing “Built AWS Lambda services…” and “No AWS
experience is claimed…”, the analysis returned `partial` and the chat answered
“The candidate has AWS experience.” citing only the positive passage. Retrieval
did not surface the contradictory chunk. This is an unresolved limitation, not a
validation defect: the claim is grounded in the cited excerpt, but the answer
ignores contradictory material elsewhere in the resume.

---

## 3. Bounded repair design

| Requirement | Implementation |
| --- | --- |
| Max one repair attempt | One extra `provider.generate` call per rejected chat response; one extra call for analysis JSON-syntax failures |
| Supply validation errors and permitted evidence | Chat repair payload includes `validation_error`, `previous_response`, `allowed_source_chunk_ids`, the same `retrieved_evidence`, `source_search`, and the original question |
| No new unsupported sources | Same evidence objects and allowed-ID list; all citation/scope/anchor/absence gates re-run on the repaired output |
| Preserve original failure in logs | Original rejection is logged by `_log_rejection`; repair outcome is logged with both request IDs |
| Sanitized error if repair fails | API still returns `502` with a generic detail; the client never sees model text |
| Report extra tokens/latency | Chat returns `ChatRepair(accepted, input_tokens, output_tokens, latency_ms)` internally and logs them; analysis logs repair request ID, category, tokens, latency, and stop reason |
| Respect cost limits | Repair runs only on validation rejection, never on success; analysis repair is limited to JSON-syntax categories; the live benchmark keeps repair disabled to preserve its 3-invocation ceiling |
| Do not compromise guarantees | Fenced-JSON tolerance only removes a presentation wrapper; every semantic gate is unchanged |

Repair is **enabled by default** in application settings (`LLM_REPAIR_ENABLED=true`)
and can be disabled without code changes. `ChatService` defaults to disabled so
existing unit tests and direct callers keep single-call behavior.

---

## 4. Code changes

| File | Change |
| --- | --- |
| `backend/app/prompts.py` | Remove analysis chunk IDs from chat payload; add exact citation-ID rule; add abort-on-no-anchor rule; exact-schema repair prompt; AWS classification rule; analysis JSON repair prompt |
| `backend/app/chat.py` | Single-fence JSON tolerance; `_validate` extraction; one bounded repair with allowed-ID list; repair token/latency accounting |
| `backend/app/analysis.py` | One bounded repair for JSON-syntax failures only (`invalid_json`, `incomplete_json`, `markdown_fence`, `surrounding_text`) |
| `backend/app/config.py` | `LLM_REPAIR_ENABLED` setting (default true) |
| `backend/app/main.py` | Pass repair settings to chat and analysis |
| `backend/tests/test_llm_reliability.py` (new) | 13 regression tests: prompt ID hygiene, repair success/failure/limit, no loose revalidation, fence acceptance/rejection, repair schema text, analysis repair success/failure/policy exclusion, prompt rules |
| `backend/tests/test_api.py` | Chat prompt contract test now asserts analysis evidence metadata is absent |
| `backend/tests/test_evaluate_benchmark.py` | Guard that the AWS `full`/100 fixture expectation is not weakened |
| `backend/scripts/verify_live_reliability.py` (new) | Bounded live verifier with attempt/rejection/repair accounting |
| `backend/scripts/diagnose_chat_live.py` (new) | Bounded raw-output diagnostic used for RC-1…RC-4 |

No application route, response schema, retrieval rule, or threshold changed. The
chat analysis payload change is server-side prompt hygiene; the API response is
unchanged.

---

## 5. Live verification results

### 5.1 Chat scenarios (after fixes)

Command: `python -m scripts.verify_live_reliability --execute-live`  
Evidence: `docs/evidence/live-demo/live-reliability-2026-12-14.json`

| Scenario | Question | Result |
| --- | --- | --- |
| Citation correctness | “Which resume passage mentions AWS services?” | **PASS** — 2 excerpts retrieved, 1 cited, citation subset of evidence |
| Grounded claims | “How does the candidate's AWS experience align with this job?” | **PASS** — 4 excerpts retrieved, 2 cited, both in scope |
| Multi-turn follow-up | “Which resume passage shows FastAPI experience?” | **PASS** — 3 excerpts, 1 valid citation |
| Unsupported / insufficient | “Does the candidate have quantum chemistry experience?” | **PASS** — abstained, 0 evidence, 0 citations, relevance `uncertain` |
| Conflicting evidence | “Does the candidate have AWS experience?” on a contradictory resume | **OBSERVED** — answered positively from one passage without acknowledging the contradiction |

Accounting for that run:

| Count | Value |
| --- | --- |
| Chat requests | 4 |
| Chat generations attempted | 4 |
| First-try successes | **4** |
| Repaired successes | 0 (repair not needed) |
| Final rejections | **0** |
| Provider requests total | 6 |
| Input / output tokens | 18,182 / 2,899 |
| Estimated generation cost | ≈ **US$0.00188** |

The earlier run in the same session, before the fence and repair-prompt fixes,
recorded 5 generations for 4 requests, 3 first-try successes, 0 repaired, and
1 final rejection (original `ungrounded_claim`, repair `invalid_schema`). That is
the direct before/after contrast in the chat path.

### 5.2 Benchmark (after prompt fix)

| Run | Strict checks | Score accuracy | Label agreement | Cost |
| --- | --- | --- | --- | --- |
| Before remediation | 0/3 (exact), 2/3 (taxonomy) | 3/3, then 2/3 | 0/3 exact | — |
| After remediation, run 1 | **3/3** | **3/3** | 3/3 exact | US$0.000473 |
| After remediation, run 2 | **3/3** | **3/3** | 1/3 exact + 2/3 taxonomy | US$0.000467 |

Both post-fix runs classified `aws-services-professional` as `full`/100 and every
case passed provenance (100%) and lexical evidence support (100%). Run 2 still
returned the phrase label `AWS cloud experience` for two cases, so the reviewed
taxonomy remains necessary; it resolved them without weakening classification.
Both runs end `REVIEW_REQUIRED`, because independent human review fields are still
pending. Benchmark status is not a general accuracy claim on three synthetic cases.

### 5.3 Analysis JSON reliability

During diagnosis, 1 of 3 structured-analysis attempts returned invalid JSON
(554 output tokens, `end_turn`, 1,928 characters). This reproduces the historical
failure. The new analysis repair is unit-tested for success, repeated failure, and
policy-failure exclusion, but it was not triggered in the final live runs; no live
repair success is claimed.

---

## 6. Before/after reliability assessment

| Dimension | Before | After | Basis |
| --- | --- | --- | --- |
| Citation validity | 5 `invalid_citations` rejections in the browser session | 0 in the final verifier; 3/3 cited sets valid | Structural ID-namespace fix + prompt rule + re-validation |
| Structured-output acceptance | Markdown fence rejected as `invalid_schema` | Fence unwrapped and semantically validated | Captured raw output + regression tests |
| Repair usefulness | Repair call invented key names and was rejected | Repair prompt states exact schema; unit-tested accept path | Captured raw repair output + tests |
| Grounded claims | 1 `ungrounded_claim` rejection | 0 in final verifier | Prompt fallback to abstention; gates unchanged |
| Abstention | Correct on unsupported question | Still correct, 0 citations | Unchanged retrieval/abstention logic |
| Multi-turn | Worked | Works, valid citation | Live verifier |
| Benchmark strict | 0/3 → 2/3 | **3/3 twice** | Live benchmark JSON |
| Conflicting evidence | Not measured | **Still weak** — one-sided answer | Live verifier, marked OBSERVED |
| Analysis JSON | Intermittent invalid JSON | Repair implemented, not live-triggered | Diagnostic evidence + unit tests |

**Residual risks:** provider nondeterminism, small sample sizes, no semantic
entailment proof, conflicting-evidence handling, and no measurement of repair
success rate across a larger corpus.

---

## 7. Verification commands and results

> Counts in this table are historical for the 2026-12-14 remediation pass. The
> later 2026-12-15 quality pass and cleanup recorded 742 passed / 66 skipped
> offline, 808 passed / 0 skipped with PostgreSQL/pgvector and Redis, and 39
> frontend tests; see [README.md](../README.md).

| Check | Result |
| --- | --- |
| `python -m ruff check .` | All checks passed |
| `python -m mypy app` | Success, 25 source files |
| `python -m pytest -q` | **748 passed, 60 skipped** |
| Full suite with PostgreSQL/pgvector + Redis | **808 passed, 0 failed, 0 skipped** |
| `npm test` / `npm run build` (frontend) | **28/28 passed**, build succeeded |
| `python -m scripts.evaluate_benchmark` | PASS (18 arithmetic cases) |
| `python -m scripts.evaluate_benchmark --mode fake` | PASS (10/10) |
| `python -m scripts.evaluate_retrieval` | PASS (12 deterministic cases) |
| `python -m scripts.evaluate_chat` | 5/5 passed |
| `python -m scripts.verify_live_reliability --execute-live` | 4 PASS, 1 OBSERVED, 0 failures |
| `python -m scripts.evaluate_benchmark --mode bedrock --execute-live …` | 3/3 strict, twice |

Reproduce the live checks (synthetic data, real credentials, cost ceiling 34):

```bash
cd backend
AWS_PROFILE=skillbridge-dev \
POSTGRES_INTEGRATION_TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@127.0.0.1:5435/skillbridge_rag_test' \
python -m scripts.verify_live_reliability --execute-live

AWS_PROFILE=skillbridge-dev AWS_REGION=ap-southeast-2 LLM_PROVIDER=bedrock \
BEDROCK_MODEL_ID=amazon.nova-lite-v1:0 \
python -m scripts.evaluate_benchmark --mode bedrock --execute-live \
  --confirmation APPROVE_BEDROCK_PILOT \
  --cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK \
  --approved-model-id amazon.nova-lite-v1:0 \
  --approved-region ap-southeast-2 \
  --output ../docs/evidence/live-demo/live-benchmark-after.json
```

Historical benchmark and pilot evidence was not modified. New post-fix runs are
stored separately with `after-remediation` / `repeat` suffixes.

---

## 8. Remaining limitations

1. **Conflicting evidence** is not handled reliably; retrieval can miss the
   contradictory passage and the answer is one-sided. Semantic conflict detection
   is not implemented.
2. **Repair success rate is unmeasured** across a larger corpus; the final live
   run needed zero repairs, and earlier repairs failed on schema.
3. **Analysis repair is not live-triggered** in the final runs; only unit tests
   cover its success path.
4. **Provider nondeterminism** remains: identical prompts produced different label
   forms and different rejection categories across runs.
5. **Three synthetic benchmark cases** do not establish general accuracy.
6. **Citation validation is membership plus lexical support, not entailment.**
7. **No production deployment, load test, or hosted auth** was exercised.
8. Benchmark exit status is `1` for `REVIEW_REQUIRED` even when all automated
   checks pass; that is existing behavior and was not changed.
