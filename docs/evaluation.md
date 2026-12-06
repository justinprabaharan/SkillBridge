# Evaluation

## Synthetic inputs and offline checks

`backend/tests/fixtures/analysis_evaluation.json` contains 18 synthetic cases with expected requirements, classifications, scores, and rationales. From `backend`, run the default deterministic evaluator with:

```text
python -m scripts.evaluate_benchmark
```

It checks score arithmetic against the fixed expected classifications and the application's scoring function. On 2026-12-03, all 18 arithmetic checks passed. This result does not measure whether a model identifies requirements correctly or produces accurate evidence or recommendations.

`backend/tests/fixtures/synthetic_five_case_grounding.json` contains five synthetic grounding cases. Offline tests use fixed provider responses to check that evidence resolves to the selected resume's canonical chunks and that unsupported evidence is not treated as proof. These tests validate application behavior, not live model quality.

## Offline golden evaluation

From `backend`, run:

```text
python -m scripts.evaluate_benchmark --mode fake
```

The separate `backend/tests/fixtures/analysis_golden.json` fixture contains 10 synthetic cases with independently specified expectations and fixed provider responses. The fake provider converts fixture quotes into chunk-local references. The runner uses the application's chunking, schema validation, evidence grounding, classification refinement, and scoring. It reports expected and actual classifications, scores, evidence sources, validation errors, and totals as reproducible JSON. It makes no AWS calls.

The current results are 10/10 cases passed, with 8/8 score matches and 12/12 classification and provenance matches. The two rejection cases have no score or evidence to compare.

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

Seven cases name relevant chunks and are scored. Vector-only candidates are reported for diagnosis but are withheld from hybrid answer evidence until relevance is calibrated.

| Mode | Recall@3 | Precision@3 | MRR | Hit rate |
| --- | --- | --- | --- | --- |
| BM25 only | 0.7143 | 0.7143 | 0.8571 | 0.8571 |
| Vector only | 1.0 | 0.5 | 0.9048 | 1.0 |
| Hybrid (RRF, lexical evidence gate) | 0.7143 | 0.7143 | 0.8571 | 0.8571 |

Other checks on hybrid results: source attribution 1.0; insufficient-evidence flag correct in 12 of 12 cases; 0 forbidden chunks (stale or other-owner) returned; 0 duplicate chunks returned. Vector-only irrelevant and semantic-only cases abstain. One of five unsupported queries still exposes a lexically matching passage that does not support the asked claim (`employment at Amazon` vs. a reference to Amazon Web Services). The resulting 20% unsupported-query evidence exposure rate is a small-fixture risk proxy, not a measured model false-answer rate.

The hybrid evidence gate retains lexical matches and lets vector ranks re-order those matches; it does not use a calibrated similarity cutoff. Thus semantic-only recall is intentionally sacrificed until vector relevance is measured. The tests in `backend/tests/test_retrieval.py` assert abstention, scoping, attribution and the known lexical-overlap exposure case. The fixture is small and hand-authored, so these numbers are not evidence of general retrieval quality. See [rag.md](rag.md) for the retrieval design.

## Structured chat contract evaluation

Run `python -m scripts.evaluate_chat` from `backend`. The five canned synthetic cases verify a supported citation, empty-evidence abstention, rejection of an unknown source ID, rejection of malformed schema output, and untrusted-passage framing. The offline result is 5/5 contract cases passed.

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

The deterministic arithmetic evaluation passes, but it does not establish LLM accuracy. Classification quality, semantic evidence relevance, and recommendation quality remain unmeasured pending live model output and independent review. No live evaluation has been run for this baseline.
