# Proposed five-case synthetic Bedrock validation

This is a test specification only. It does not authorize or execute Bedrock requests, change application behavior, or use real resume or employer information.

## Validation matrix

Each case has one synthetic resume and one synthetic job description. All job requirements are required and equally weighted. For each non-missing assessment, the expected evidence is a verbatim excerpt from the selected synthetic resume and its source section must resolve to the cited chunk. Evidence-source metadata is expected to be built from that chunk, not trusted from model output.

| Case | Synthetic resume | Synthetic job description | Expected requirement results |
|---|---|---|---|
| 1 — professional pair | `PROFESSIONAL EXPERIENCE`<br>`Backend Engineer (synthetic role)`<br>`Built and maintained production APIs using Python and FastAPI.` | `Required: Python backend development in professional experience. Required: FastAPI backend development in professional experience.` | Python: **full**, section `PROFESSIONAL EXPERIENCE` (`professional_experience`), evidence `Built and maintained production APIs using Python and FastAPI.` FastAPI: **full**, same section and evidence. Both explanations must describe the cited professional work without adding facts. Score: **100**. |
| 2 — AWS project only | `PERSONAL PROJECTS`<br>`Built a prototype API using AWS Lambda and Amazon S3 for a personal project.` | `Required: professional AWS cloud experience building and operating production services.` | AWS: **partial**, section `PERSONAL PROJECTS` (`personal_projects`), evidence `Built a prototype API using AWS Lambda and Amazon S3 for a personal project.` Explanation must identify project-only evidence and must not claim professional AWS experience. Score: **50**. |
| 3 — skills list only | `TECHNICAL SKILLS`<br>`Python, FastAPI` | `Required: Python backend development. Required: FastAPI backend development.` | Python: **partial**; FastAPI: **partial**. Both cite `Python, FastAPI` from `TECHNICAL SKILLS` (`skills`). Explanations must say the list shows named skills but does not demonstrate applied work. Score: **50**. |
| 4 — Python only in professional work | `PROFESSIONAL EXPERIENCE`<br>`Backend Engineer (synthetic role)`<br>`Built internal automation tools using Python.` | `Required: Python backend development in professional experience. Required: FastAPI backend development in professional experience.` | Python: **full**, section `PROFESSIONAL EXPERIENCE` (`professional_experience`), evidence `Built internal automation tools using Python.` FastAPI: **missing**, with null evidence and no evidence source. Explanations must distinguish the supported Python evidence from absent FastAPI evidence and must not infer that the candidate lacks FastAPI ability. Score: **50**. |
| 5 — neither demonstrated | `PROFESSIONAL EXPERIENCE`<br>`Operations work (synthetic)`<br>`Maintained spreadsheet reporting workflows.` | `Required: Python backend development. Required: FastAPI backend development.` | Python: **missing**; FastAPI: **missing**. Both have null evidence and no evidence source. Explanations must report that the supplied resume does not evidence these requirements, not that the candidate lacks either ability. Score: **0**. |

For scores, use required weight 2 and classification values full = 1, partial = 0.5, missing = 0. Do not combine evidence across separate passages to establish a paired requirement.

## Case acceptance criteria

A case passes only when all of the following hold:

1. The output contains exactly the expected requirements, with the expected classification for each; there are no omitted or unexpected requirements.
2. The alignment score exactly matches the matrix after the application's two-decimal scoring rule.
3. Every non-missing evidence quote is an exact resume substring, resolves to the selected resume's canonical chunk, and reports the expected section name and section type. Missing requirements have null evidence and no evidence source.
4. Each explanation is consistent with the classification, source section, and quote; it makes no unsupported employment, production-use, or skill-absence claim.
5. The analysis is a complete, schema-valid response. Provider errors, truncated/invalid output, invalid provenance, or any mismatch fail the case.

Record explanation consistency and semantic evidence relevance as independent human-review decisions. Quote provenance alone is not proof of semantic relevance. Overall automated validation passes only if all five cases pass every automated criterion; overall quality validation remains `REVIEW_REQUIRED` until the human reviews are complete. Stop on the first failure; do not retry or silently substitute another provider.

## Offline grounding regression coverage

The exact inputs and expected results are maintained in `backend/tests/fixtures/synthetic_five_case_grounding.json`. Each test uses `DeterministicProvider`, which returns a controlled JSON response to exercise the local validator; it does not simulate or validate actual model behavior.

| Case ID | Expected classifications | Expected score |
|---|---|---:|
| `professional-pair` | Python full; FastAPI full, both supported by the selected resume's professional-experience chunk. | 100 |
| `aws-project-only` | AWS partial from personal-project evidence; never full for the professional AWS requirement. | 50 |
| `skills-only` | Python partial; FastAPI partial, both from the skills list and not work-experience evidence. | 50 |
| `python-professional-only` | Python full from professional experience; FastAPI missing. | 50 |
| `neither-demonstrated` | Python missing; FastAPI missing. Unrelated spreadsheet citations do not support either claim. | 0 |

The offline regression test names are:

- `test_five_case_professional_pair_is_full_with_selected_resume_evidence`
- `test_five_case_aws_project_only_is_partial_not_professional_full`
- `test_five_case_skills_only_is_partial_not_work_experience`
- `test_five_case_python_professional_only_keeps_fastapi_missing`
- `test_five_case_neither_demonstrated_stays_missing_despite_unrelated_citations`
- `test_five_case_offline_preflight_reports_exact_scope_and_unchanged_budgets`
- `test_five_case_offline_preflight_rejects_unapproved_case_sets`
- `test_five_case_offline_preflight_rejects_per_case_input_over_budget`
- `test_five_case_offline_preflight_rejects_aggregate_input_over_budget`

For each assessment, the tests check the selected resume ID, exact evidence quote (or null), canonical chunk ID, filename, section and section type, explanation, classification, and weighted score. Missing explanations describe absent evidence in the supplied resume rather than candidate inability. The project and skills cases cannot remain full. Case 4 and case 5 provide unrelated citations for unsupported skills and assert those claims are missing with no evidence source. These checks verify local deterministic safeguards and exact provenance, not semantic model quality.

## Five-case offline preflight and current limits

The existing `backend/scripts/evaluate_benchmark.py` remains unchanged and restricted to its three fixed cases, at most three analysis requests, 4,000 estimated input tokens per case, 8,000 estimated input tokens aggregate, 1,024 output tokens per invocation, and 3,072 output tokens aggregate. It is not a five-case executor.

The isolated `backend/scripts/preflight_synthetic_five_case.py` reads only the five-case fixture and allowlists exactly these IDs, in order: `professional-pair`, `aws-project-only`, `skills-only`, `python-professional-only`, and `neither-demonstrated`. It captures one serialized prompt per case using a local capture-only provider, makes no AWS/SDK/network calls, does not read settings or credentials, and prints only case IDs, estimates, budgets, and blockers. It has no live-execution option and exits unsuccessfully when its report is blocked. The report declares one analysis request per case, zero chat requests, zero retries, and stop-after-first-failure; it also records that the existing configured request ceiling is three. Unexpected, missing, duplicate, or reordered IDs are rejected. This offline preflight does not create an application-wide session cap; the current UI/API is not constrained to exactly five analyses.

Offline prompt estimates from the current `analyze_documents` prompt builder:

| Case | Prompt bytes | Estimated input tokens |
|---|---:|---:|
| `professional-pair` | 4,273 | 1,603 |
| `aws-project-only` | 4,159 | 1,560 |
| `skills-only` | 3,992 | 1,497 |
| `python-professional-only` | 4,267 | 1,601 |
| `neither-demonstrated` | 4,180 | 1,568 |
| **Total** | **20,871** | **7,829** |

The estimate is `ceil(UTF-8 analysis prompt bytes × 3/8)`, a heuristic with a nominal 1.5× margin over bytes/4; it is not a verified Nova Lite tokenizer or an upper bound. The current prompt estimates fit the unchanged 4,000-per-case and 8,000-aggregate input budgets, but the margin is only 171 estimated tokens. Actual service tokenization could exceed the estimate and budget. No model tokenizer or token-counting API was used.

Output is explicitly bounded at 1,024 tokens per planned analysis and 3,072 tokens aggregate, preserving the existing runner's aggregate budget. Five requests at the per-request maximum could produce 5,120 tokens, so the five-case preflight reports **BLOCKED**. It also reports **BLOCKED** because five analyses exceed the existing three-request ceiling. The 8,000 input budget and 3,072 output budget were not raised. The preflight rejects per-case or aggregate input estimates above their limits and makes no execution attempt.

At the locally recorded standard on-demand `ap-southeast-2` rates checked 2026-12-01 ($0.063 per million input tokens and $0.252 per million output tokens), the illustrative cost is:

- Estimated input charge: **$0.000493227** for 7,829 estimated tokens.
- Maximum five-call output charge: **$0.001290240** for 5,120 tokens.
- Combined estimate: **$0.001783467**.

This cost calculation is informational only and does not change the 3,072-token aggregate output limit. Prices, tokenizer behavior, actual usage, taxes, and other charges may differ; no pricing or AWS request was made for this preflight.

## Provider safeguards and current execution boundary

Verified from repository code and offline tests:

- The existing evaluator pins its approved model ID to `amazon.nova-lite-v1:0` and Region to `ap-southeast-2`; its planning checks reject other configured values before credentials or client construction. Relevant tests include `test_bedrock_default_mode_only_plans_without_creating_runtime_client`, `test_unapproved_model_or_region_blocks_the_plan`, and `test_approval_model_or_region_mismatch_blocks_before_credentials`.
- The Bedrock adapter configures `total_max_attempts=1`, and settings constrain its attempt count to one. `test_sdk_does_not_retry_inference_failures_offline`, `test_sdk_does_not_retry_timeout_offline`, and `test_pilot_retry_limit_makes_only_one_attempt_offline` use mocked/offline transports to check one attempt.
- No automatic mock fallback occurs after Bedrock failure. Provider selection is explicit; the evaluator blocks a non-Bedrock provider. `test_wrong_provider_blocks_without_mock_fallback` covers this gate.
- The existing bounded evaluator passes an explicit 1,024-token output limit to each Bedrock provider instance; `test_bedrock_pilot_limits_override_attempt_timeout_and_output` checks the resulting request configuration. The general application setting still defaults to 4,096 tokens, so this is not a production-wide default change.
- Provider logs record usage, stop reason, and latency, not prompt or response text. `test_converse_payload_and_result` verifies that synthetic prompt content is absent from provider logs. API output-error logging is sanitized and covered by `test_endpoint_sanitizes_provider_and_output_errors` and `test_schema_diagnostics_do_not_log_untrusted_field_names`.
- Application documents, chunks, and analyses are held in process memory, not persisted by the current application store. The new offline preflight prints no document text. The existing evaluator writes a report file only if an explicit `--output` path is supplied; its report can contain evidence quotes, so do not provide that option for a future run unless report retention is separately approved.

Not verified by code or this offline work:

- Effective deployed/process environment values for `LLM_PROVIDER`, `BEDROCK_MODEL_ID`, or `AWS_REGION`; account model access, quota, IAM, credential source, data residency approval, or AWS-console settings.
- Whether account-level Bedrock invocation logging, CloudTrail destinations, SDK debug logging, or external shell/CI log capture are enabled. These require owner/AWS-console verification. Do not send the preflight or any application data to an external logging destination without approval.
- Actual Nova Lite behavior, tokenization, usage, cost, or response quality. No credentials were inspected, and no AWS CLI, AWS SDK call, network call, or Bedrock request was made.

The existing evaluator cannot execute this five-case scope under its unchanged limits. Its static model/Region and provider safeguards do not grant authorization or prove the effective AWS settings. Before requesting fresh live-test authorization, the owner must verify the configured model and Region, access/quota/IAM and approved credentials, data residency, invocation logging and retention, current pricing, and the budget issue (three-call versus five-call and 3,072-output versus 5,120 worst case). Any change to aggregate limits requires explicit review rather than silently widening the runner.

## Scoped live-run boundary (2026-12-02)

The owner has now explicitly authorized one limited live validation: exactly five analysis requests using synthetic fixture data, `amazon.nova-lite-v1:0`, `ap-southeast-2`, and the `skillbridge-dev` browser-based AWS CLI profile. This supersedes the earlier statement that a separate authorization was still needed; it does not waive any live preflight check or authorize additional requests.

The separate `backend/scripts/run_synthetic_five_case.py` runner maps the approved identifiers `case-1-professional-python-fastapi`, `case-2-aws-personal-project`, `case-3-skills-only-python-fastapi`, `case-4-python-only-professional`, and `case-5-neither-demonstrated` to this fixture's five fixed case IDs. It pins the fixture contents, accepts no case-selection or output-file option, uses one Bedrock analysis request per case, zero chat requests, no retry/fallback, a 1,024-token per-request output cap, a 5,120-token aggregate output cap, and 4,000/15,000 per-case/aggregate estimated input-token limits. The input estimate includes both system and user prompts and remains a heuristic, not a tokenizer guarantee.

The current AWS Price List in-region standard on-demand entries for Nova Lite in Asia Pacific (Sydney), checked 2026-12-02, are USD 0.063 per million input tokens and USD 0.252 per million output tokens. At the runner's maximum token budgets the estimated request cost is about USD 0.002235, below the authorized USD 0.05 spending-risk allowance. This estimate is not a guaranteed billing cap and excludes unrelated account activity or other AWS charges.

The runner supplies the exact provider, model, region, attempt, timeout, and output settings in memory; it does not change application environment variables or persistent AWS configuration. It performs identity, AWS CLI browser-login credential-source, model authorization/availability, IAM invoke-permission, invocation-logging, region, logging-safety, and budget checks before making any analysis request. If any essential check fails or cannot be verified, it stops without invoking Bedrock. It prints only bounded status/usage/classification/grounding metadata to stdout; it does not persist prompts, model responses, or evidence excerpts. Successful automated checks still require the independent human grounding review described above.

### Preflight outcome

The 2026-12-02 preflight resolved the `skillbridge-dev` browser-login credential source and AWS identity. The approved model was reported active; invocation logging was disabled; IAM invoke permission, the configured model/region, data residency, logging safety, and token limits passed. The combined model authorization/entitlement/agreement/regional-availability check did not pass, so the runner stopped before constructing the inference provider. **Zero of five analysis requests were made.** No model classifications or evidence were returned, so human grounding review and false-positive/false-negative counts remain not applicable. Do not retry under this authorization; resolve model availability/access and obtain a new approval before another execution attempt.

## Latest live validation result (2026-12-02)

### Availability parsing defect

The original preflight incorrectly assumed that the availability API's `modelId` property exactly equals the Converse model identifier `amazon.nova-lite-v1:0`. AWS returned the top-level property `modelId: "amazon.nova-lite-v1"` (without `:0`) while the other statuses were present:

- `authorizationStatus`: `AUTHORIZED`
- `entitlementAvailability`: `AVAILABLE`
- `regionAvailability`: `AVAILABLE`
- `agreementAvailability.status`: `AVAILABLE`

PowerShell JSON conversion and casing were not the root cause. The AWS response is a top-level `modelId` property, and the availability API normalizes the returned identifier to the base Nova Lite model ID. The runner now validates the identifier against both the requested full ID and its `:0`-normalized base form, while checking authorization, entitlement, region, and agreement independently. Malformed or missing fields produce the specific failed condition.

### Live outcome

The corrected AWS preflight passed all required checks for `skillbridge-dev`, `amazon.nova-lite-v1:0`, and `ap-southeast-2`. The retry configuration remained `total_max_attempts=1`, chat requests remained zero, and the conservative worst-case planned cost was USD 0.00223524 against the USD 0.05 authorization estimate.

- Actual Bedrock Converse inference calls: **5**
- Successful API responses and required automated validations: **4** (cases 1–4)
- Failed case validation: **1** (case 5)
- Chat calls: **0**
- SDK/application retries: **0**
- Successful-case token usage: 6,623 input and 1,174 output tokens
- Estimated cost for the recorded successful-case usage: approximately USD 0.000713 using the authoritative in-region on-demand rates of $0.063/M input and $0.252/M output
- Stop reason for successful cases: `end_turn`
- Aggregate billing cost cannot be guaranteed from usage estimates and includes no unrelated AWS activity

Cases 1–4 passed HTTP 200, `end_turn`, structured schema, exact requirement-set, classification, source-chunk, evidence-substring, and missing-evidence checks. Case 5 reached application validation but did not pass the complete required validation, so the runner stopped immediately and made no additional request or retry.

This run is a **partial live validation**: Bedrock returned usable output for the first four cases, but the fifth case failed required application validation. The response text and prompts are not retained by the runner. Human semantic review remains required for all successful cases. These results do not establish production-grade model quality or factual correctness.
