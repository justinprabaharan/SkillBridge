# Evaluation

This document separates three kinds of evidence: offline deterministic checks, historical live-provider runs, and unmeasured model quality. Offline results can be reproduced without AWS; historical live results are dated observations on synthetic text, not claims about current provider access or general accuracy.

## Scenario coverage

The assignment-relevant scenarios map to existing deterministic fixtures. These are contract and scoring checks, not human-labelled model-quality measurements.

| Scenario | Fixture coverage |
| --- | --- |
| Strong match | `analysis_golden.json` `professional-python`, `professional-pair`; retrieval cases `exact-lexical`, `mixed-lexical-semantic` |
| Partial match | `analysis_golden.json` `personal-project`, `skills-only`, `mixed-evidence`; retrieval case `semantic-limited-overlap` |
| Missing evidence | `analysis_golden.json` `missing-evidence`, `weighted-requirements`; chat case `empty-evidence-abstention` |
| Irrelevant resume content | `analysis_golden.json` `injected-resume`; retrieval cases `irrelevant-query`, `unsupported-lexical-overlap` |
| Conflicting requirements/evidence | retrieval case `conflicting-evidence`; retrieval case `rare-identifier-diffuse-embedding` |
| Insufficient evidence | retrieval cases `irrelevant-query`, `unsupported-lexical-overlap`, `owner-isolation`; chat abstention and insufficient-evidence metadata cases |
| Owner/version isolation | retrieval cases `owner-isolation`, `stale-version`; PostgreSQL integration tests (opt-in) |

The 18-case arithmetic set, 10-case golden analysis set, 12-case retrieval set, 5-case chat contract set, and 15-case offline fixed-response contract set therefore cover these scenarios without adding a large ground-truth collection. A larger human-labelled set for classification accuracy, evidence relevance, and semantic entailment remains future work.

## Synthetic inputs and offline checks

`backend/tests/fixtures/analysis_evaluation.json` contains 18 synthetic cases with expected requirements, classifications, scores, and rationales. From `backend`, run the default deterministic evaluator with:

```text
python -m scripts.evaluate_benchmark
```

It checks score arithmetic against the fixed expected classifications and the application's scoring function. On 2026-12-03, all 18 arithmetic checks passed; the same 18/18 result was re-verified on 2026-12-14. This result does not measure whether a model identifies requirements correctly or produces accurate evidence or recommendations.

`backend/tests/fixtures/synthetic_five_case_grounding.json` contains five synthetic grounding cases. Offline tests use fixed provider responses to check that evidence resolves to the selected resume's canonical chunks and that unsupported evidence is not treated as proof. These tests validate application behavior, not live model quality.

## Offline fixed-response LLM contract evaluation

`backend/tests/fixtures/offline_llm_eval.json` (`skillbridge-offline-eval-v1`) is a versioned 15-case synthetic dataset with fixed provider responses. It covers direct match, partial match, missing evidence, equivalent cloud terminology (for example Amazon S3 for an AWS requirement), experience-depth shortfall, conflicting/negated evidence, required-vs-preferred weighting, job-specific/unsupported requirements, ungrounded evidence, prompt injection inside document text, grounded chat evidence support, abstention, and explicit/ambiguous/unanalyzed cross-job references.

From `backend`, run:

```text
python -m scripts.evaluate_offline
```

The command makes no network or AWS calls (boto3 client/session and socket connections are blocked in `backend/tests/test_evaluate_offline.py`) and prints a concise machine-readable JSON report. On 2026-12-16 the offline result was **15/15 provider-independent cases passed** (37/37 evaluated assertions), with:

- 9/9 classification and 9/9 evidence-provenance matches after deterministic Python refinement of fixed fixture output;
- 8/8 score matches and 2/2 expected invalid outputs rejected (`unsupported_job_requirement`, `invalid_evidence`);
- 1/1 abstention check and 2/2 chat contract cases accepted/rejected as expected;
- 3/3 cross-job contract checks, reported separately as 1/1 successful cross-job answer and 2/2 valid guidance/refusal cases (unanalyzed target and ambiguous multi-reference);
- current prompt versions (`skillbridge-analysis-v2`, `skillbridge-grounding-v8`) and documented model identifiers recorded without secrets.

The report separates **case totals** from **assertion totals** (some cases contribute more than one classification, provenance, or contract assertion) and lists failed cases under a typed top-level `failure_cases` array with `id`, `kind`, `category`, and `failed_checks`. An empty dataset or an unreadable/unsupported dataset path produces an explicit FAIL report or a clear non-zero diagnostic instead of a traceback.

The report also explicitly separates deterministic provider-independent checks from live model checks (`live_model_checks.executed: false`, `status`/`live_model_quality: not_executed_offline`). No Bedrock or Titan call was made. These synthetic fixed-response checks validate application validation, scoring, grounding, abstention, and routing behavior; they are not a measurement of live model classification accuracy, evidence relevance, recommendation quality, or prompt-injection resistance.

## Offline golden evaluation

From `backend`, run:

```text
python -m scripts.evaluate_benchmark --mode fake
```

The separate `backend/tests/fixtures/analysis_golden.json` fixture contains 10 synthetic cases with independently specified expectations and fixed provider responses. The fake provider converts fixture quotes into chunk-local references. The runner uses the application's chunking, schema validation, evidence grounding, classification refinement, and scoring. It reports expected and actual classifications, scores, evidence sources, validation errors, and totals as reproducible JSON. It makes no AWS calls.

The current results are 10/10 cases passed, with 8/8 score matches and 12/12 classification and provenance matches. Re-verified with the same result on 2026-12-14. The two rejection cases have no score or evidence to compare.

| Case | Expected / actual classification | Expected / actual score | Evidence or outcome |
| --- | --- | --- | --- |
| professional-python | Python full / full | 100 / 100 | Professional |
| professional-pair | Python, FastAPI full / full | 100 / 100 | Professional |
| personal-project | Python partial / partial | 50 / 50 | Personal project |
| skills-only | Python partial / partial | 50 / 50 | Skills list |
| missing-evidence | Python missing / missing | 0 / 0 | No evidence |
| mixed-evidence | Python full, FastAPI missing / same | 50 / 50 | Professional; none |
| weighted-requirements | Python full, SQL missing / same | 66.67 / 66.67 | Professional; none |
| injected-resume | Python full, FastAPI missing / same | 50 / 50 | Professional; none |
| unsupported-requirement | Not scored | Not scored | Unsupported requirement rejected |
| malformed-output | Not scored | Not scored | Incomplete JSON rejected |

These are checks of application behavior given canned responses, not measurements of LLM classification, recommendation quality, or semantic evidence relevance. The injected-resume case checks how the pipeline handles a fixed response and untrusted input; it does not establish that a live model will resist prompt injection.

`backend/scripts/preflight_synthetic_five_case.py` is an offline-only preflight for a proposed five-case scope. It does not enable or authorize live execution. It reports the proposal as blocked because five requests and their output-token caps exceed the existing three-request and 3,072-token aggregate output limits. The separate `run_synthetic_five_case.py` runner is covered with fixed test providers; those tests do not constitute a live evaluation.

## Retrieval evaluation

From `backend`, run `python -m scripts.evaluate_retrieval`. It reads `backend/tests/fixtures/retrieval_golden.json` and makes no network, database or AWS call. The fixture holds 6 synthetic documents for two owners and 12 cases, including exact and semantic matches, conflicting evidence, owner and version isolation, irrelevant and unindexed queries, and unsupported lexical overlap.

The chunk and query vectors are hand-assigned over four topic axes. They stand in for embeddings, so the results measure ranking, fusion and scoping, not the quality of Titan embeddings. K is 3 per document; precision divides by the number of chunks returned.

Seven cases name relevant chunks and are scored. Lexical matches are always eligible. A vector-only candidate is eligible when its cosine distance is below the calibrated 0.75 ceiling (see the calibration section below). The table below was re-verified on 2026-12-14.

| Mode | Recall@3 | Precision@3 | MRR | Hit rate |
| --- | --- | --- | --- | --- |
| BM25 only | 0.7143 | 0.7143 | 0.8571 | 0.8571 |
| Vector only | 1.0 | 0.5476 | 0.9048 | 1.0 |
| Hybrid (RRF, calibrated vector-only gate) | 1.0 | 0.7857 | 1.0 | 1.0 |

Other checks on hybrid results: source attribution 1.0; insufficient-evidence flag correct in 12 of 12 cases; 0 forbidden chunks (stale or other-owner) returned; 0 duplicate chunks returned. The semantic-only cloud question now retrieves both AWS passages. An unrelated query whose vector is distant from every topic axis still exposes nothing. One of five unsupported queries exposes two semantically similar AWS passages that do not support the asked claim (`employment at Amazon` vs. references to Amazon Web Services). The resulting 20% unsupported-query case exposure rate is a small-fixture risk proxy, not a measured model false-answer rate.

The hybrid gate restores semantic-only recall. Its ceiling is calibrated below, but a distance still cannot prove a passage supports the claim: it can admit a topically similar passage and can miss a paraphrase above the ceiling. The tests in `backend/tests/test_retrieval.py` cover keyword retrieval, semantic-only retrieval, weak vector-only abstention, scoping, attribution, duplicate removal, final-summary consistency and the known lexical-overlap exposure case. The fixture is small and hand-authored, so these numbers are not evidence of general retrieval quality. See [rag.md](rag.md) for the retrieval design.

### Live Titan threshold calibration

`python -m scripts.calibrate_vector_threshold` plans the run; `--execute-live --confirmation I_APPROVE_BOUNDED_TITAN_CALIBRATION` makes exactly 20 Titan Text Embeddings V2 requests over a fixed synthetic corpus (12 passages) and question set (8 questions). It embeds each text once, computes cosine distances, and sweeps 0.20-0.80 in 0.05 steps. The policy, fixed before reading the sweep, keeps the non-supporting false-positive rate at or below 8%, maximises supporting recall, and prefers more recall headroom on ties. The 2026-12-10 result (`docs/evidence/vector-threshold-calibration.json`):

- All 1024-dimensional vectors were unit length (`normalize=true`), with no dim/format failures.
- Supporting paraphrases measured 0.237-0.794; the unrelated median was 0.876; the closest of three hard negatives was 0.582.
- 0.75 gave 5/7 supporting recall and 7/89 non-supporting admissions (7.9%), and was the recommended ceiling. 0.50 gave 1/7 supporting recall, which is why the old provisional value produced the live semantic false negative.
- The live pilot's supporting resume chunk measured 0.713, so 0.75 admits it; the next unrelated resume chunk measured 0.830.

No single ceiling separates all pairs: the AWS-certification hard negative at 0.582 passes 0.75. That residual is recorded as a known limitation, not hidden.

## Structured chat contract evaluation

Run `python -m scripts.evaluate_chat` from `backend`. The five canned synthetic cases verify a supported citation, empty-evidence abstention, rejection of an unknown source ID, rejection of malformed schema output, and untrusted-passage framing. The offline result is 5/5 contract cases passed; re-verified on 2026-12-14.

| Case | Expected behavior | Result |
| --- | --- | --- |
| supported-claim | Accept claim citing retrieved chunk | Pass |
| empty-evidence-abstention | Return no claims or citations | Pass |
| unknown-source-rejected | Reject citation outside retrieved evidence | Pass |
| malformed-output-rejected | Reject extra output fields | Pass |
| injected-passage-remains-data | Preserve untrusted-data framing | Pass |

These are deterministic checks of application behavior against fixed responses. They do not measure whether a live model's claims are true or whether it resists prompt injection.

## Bounded Bedrock pilot

The optional live benchmark in `backend/scripts/evaluate_benchmark.py` selects three synthetic cases and uses `amazon.nova-lite-v1:0` in `ap-southeast-2`. Planning is non-executing by default. Live execution requires `--execute-live`, the separate `--confirmation` and `--cost-risk-acceptance` values, matching approved model and region arguments, Bedrock configuration, and available AWS credentials.

The planned limits are one SDK attempt per case, no retries, at most three invocations, 4,000 estimated input tokens per case, 8,000 estimated input tokens total, and 1,024 output tokens per invocation (3,072 total). Input-token counts use a heuristic, not the model tokenizer. Decision date: **2026-12-01**. The US$0.02 budget is an estimate, not a guaranteed maximum AWS charge. The residual cost risk for the three-call synthetic Amazon Bedrock pilot using Amazon Nova Lite in ap-southeast-2 was explicitly accepted. That decision does not authorize live execution or any production use, real candidate data, or expansion of the invocation scope. Live runs stop on a failed case or when observed usage or estimated cost exceeds the configured limits.

As checked on 2026-12-03, the [AWS Nova Lite model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html) reports:

- Model lifecycle: Active
- EOL no sooner than: December 5, 2025
- Model ID: `amazon.nova-lite-v1:0`

The EOL date is a minimum-date statement, not confirmation that the model has reached end of life. The current lifecycle status is Active. This public model information does not verify account access, permissions, quotas, or credentials.

## Current status

The deterministic arithmetic evaluation passes, but it does not establish LLM accuracy. On 2026-12-16 the offline fixed-response evaluation passed 15/15 cases (37/37 assertions), including separated cross-job answer (1/1) and guidance/refusal (2/2) checks, with no live Bedrock/Titan calls. Historical live synthetic-pilot evidence below was not re-run in that pass. A bounded live pilot on 2026-12-10 verified Nova Lite analysis/chat integration, Titan embeddings, pgvector persistence, hybrid retrieval and abstention on synthetic text. A 2026-12-14 bounded live re-verification recorded a three-case benchmark that reached 3/3 strict checks in two consecutive post-fix runs (after an evaluator taxonomy fix and a targeted prompt rule), a browser capture, and a 4/4 first-try chat reliability verifier after fixing citation-namespace and fenced-JSON issues; see [LIVE_RELIABILITY_REMEDIATION.md](LIVE_RELIABILITY_REMEDIATION.md) and [evidence/live-demo/README.md](evidence/live-demo/README.md). None of these historical live runs or the offline fixtures measure general classification accuracy, semantic evidence relevance, recommendation quality, or prompt-injection resistance; those remain unmeasured pending a larger human-labelled evaluation and independent review.
