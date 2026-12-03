# Evaluation

## Synthetic inputs and offline checks

`backend/tests/fixtures/analysis_evaluation.json` contains 18 synthetic cases with expected requirements, classifications, scores, and rationales. From `backend`, run the default deterministic evaluator with:

```text
python -m scripts.evaluate_benchmark
```

It checks score arithmetic against the fixed expected classifications and the application's scoring function. On 2026-12-03, all 18 arithmetic checks passed. This result does not measure whether a model identifies requirements correctly or produces accurate evidence or recommendations.

`backend/tests/fixtures/synthetic_five_case_grounding.json` contains five synthetic grounding cases. Offline tests use fixed provider responses to check that evidence resolves to the selected resume's canonical chunks and that unsupported evidence is not treated as proof. These tests validate application behavior, not live model quality.

`backend/scripts/preflight_synthetic_five_case.py` is an offline-only preflight for a proposed five-case scope. It does not enable or authorize live execution. It reports the proposal as blocked because five requests and their output-token caps exceed the existing three-request and 3,072-token aggregate output limits. The separate `run_synthetic_five_case.py` runner is covered with fixed test providers; those tests do not constitute a live evaluation.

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
