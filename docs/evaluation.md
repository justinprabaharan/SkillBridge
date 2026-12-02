# Evaluation plan

Offline tests cover normalization, chunk metadata, upload bounds, owner/document scope, full/partial/missing scores, fixed required/preferred weights, duplicate normalized names, malformed output, ungrounded quotes, provider errors, and the evaluation execution gate using test doubles.

The controlled synthetic inventory is [backend/tests/fixtures/analysis_evaluation.json](../backend/tests/fixtures/analysis_evaluation.json). It contains 18 independently specified Bedrock-dependent cases. Deterministic tests check application safeguards and score arithmetic; they do not establish model quality. Any live evaluation must use synthetic inputs only.

## Deterministic evaluation

Run the backend tests and deterministic score comparison from `backend`:

```powershell
python -m pytest -q
python scripts\evaluate_benchmark.py --mode deterministic --output deterministic-run.json
```

The deterministic report includes the dataset SHA-256, Git revision/worktree state, scoring policy, timestamp, aggregate metrics, and individual fixture results. The 18 checks validate score arithmetic only; model classification, evidence relevance, and recommendation quality require a separate live run and independent review.

## Owner-approved Bedrock pilot configuration

The owner-selected configuration for this bounded pilot is Amazon Bedrock Runtime Converse, model ID `amazon.nova-lite-v1:0`, in `ap-southeast-2` (Sydney). The estimated budget is **US$0.02**; scope is exactly the three synthetic cases below, one invocation per case, at most three invocations, no retries, and at most 1,024 output tokens per invocation. Model and Region are configurable as `BEDROCK_MODEL_ID` and `AWS_REGION`; the local example keeps `LLM_PROVIDER=mock`, so configuring them does not enable execution. The pilot accepts no alternate model, Region, inference profile, or pricing tier.

AWS's [Nova Lite model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html) lists model ID `amazon.nova-lite-v1:0`, a 300K-token context, 10K maximum output, text input/output, and Converse compatibility. Its regional table lists direct in-Region availability in `ap-southeast-2`. AWS's [Converse guide](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html) says Converse is a Bedrock Runtime API and requires `bedrock:InvokeModel`; the selected model card lists native structured outputs as unsupported, so the existing prompted JSON and local schema validation remain necessary. The model card currently says lifecycle Active while also listing an EOL no sooner than 2025-12-05, a date now past; recheck lifecycle information before any future live approval.

These are public service-documentation findings only. They do **not** establish this AWS account's model entitlement, EULA status, IAM permissions, quota, or access. AWS's [regional availability guide](https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html) distinguishes direct in-Region invocation from cross-Region inference; the pilot uses the direct model ID and will not select an inference profile. Documentation and pricing sources checked **2026-12-01**.

### Recorded owner decision: residual cost risk

Decision date: **2026-12-01**.

> "The owner explicitly accepts the residual cost risk for the three-call synthetic Amazon Bedrock pilot using Amazon Nova Lite in ap-southeast-2. The US$0.02 budget is an estimate, not a guaranteed maximum AWS charge. This acceptance applies only to the bounded synthetic pilot and does not authorize live execution, production usage, real candidate data, or any expansion of the invocation scope."

This decision records the owner-accepted risk that actual AWS charges may exceed the estimate. It grants no permission for IAM changes, credentials, model access, data residency approval, invocation logging, retention, production use, or live execution. The execution gate remains separate and requires explicit later authorization.

### Nova Lite lifecycle correction

Documentation checked on **2026-12-01**. The current Nova Lite model card reports **Model lifecycle: Active** for `amazon.nova-lite-v1:0`, lists Converse support, and lists direct in-Region availability in `ap-southeast-2`. Its older **EOL no sooner than: December 5, 2025** field is a minimum-date statement under the lifecycle policy for models launched before September 7, 2026. A past minimum date does not establish that the model has entered Legacy or EOL; the current model-card status is the controlling published status for this audit.

This Active status must not be interpreted as indefinitely guaranteed. Recheck the model card and lifecycle status immediately before any separately approved execution. Account entitlement and the regional lifecycle can differ from public availability and must not be inferred from this audit.

AWS's [Amazon Bedrock pricing page](https://aws.amazon.com/bedrock/pricing/) and [Sydney public price-list index](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/ap-southeast-2/index.json) list the following standard on-demand in-Region text-token rates, in USD per million tokens, checked 2026-12-01:

| Model / Region | Input | Output |
|---|---:|---:|
| Nova Lite / `ap-southeast-2` | $0.063 | $0.252 |

These rates apply only to standard on-demand token input/output in the selected Region, before tax. They do not assume Flex, Priority, Batch, Reserved, cross-Region/inference-profile routing, caching, or other AWS charges. AWS prices can change; recheck the published rate and tier immediately before any separately approved execution.

At the published output rate, increasing an output cap from 2,048 to 4,096 tokens adds at most about **$0.00052 per invocation** if all 2,048 additional tokens are generated, or **$0.00155 across three calls**. Relative to the approved 1,024-token pilot cap, a 4,096-token cap would add at most about **$0.00232 across three calls** under the same full-use assumption. Billing is based on actual generated tokens, not the configured cap; the approved pilot budget and its 1,024-token cap are unchanged by this estimate.

## AWS account access readiness checklist

Public findings:

- Nova Lite's public model card identifies `amazon.nova-lite-v1:0`, Converse support, and direct in-Region availability in `ap-southeast-2`.
- Commercial-Region access to most Bedrock models is enabled by default; for third-party models, first use may initiate an AWS Marketplace subscription in the background.
- Nova Lite is an Amazon model, not a third-party Anthropic/Cohere/etc. provider. No Anthropic first-time-use form or assumption of third-party-provider activation is applicable on that basis; automatic enablement and account-level restrictions remain possible.

Account-specific checks not performed:

- Valid AWS payment method and any account-level subscription or Marketplace prerequisite.
- EULA/account terms accepted or organization approval if the owner's governance requires it.
- Bedrock service quota and any Nova Lite model/regional throttling quota.
- IAM identity permissions, organization SCPs/RCPs, permission boundaries, and denied actions.
- Whether the account has additional access restrictions or sales approval for the model.

Console checks the owner must perform before any future live attempt:

1. Confirm Nova Lite is available and shows Active in the Bedrock model catalog in `ap-southeast-2`.
2. Confirm the account payment method and, if the selected account has an organization, relevant governance approval.
3. Confirm any Bedrock model-access or Marketplace prerequisite is complete for the account.
4. Confirm service quotas and IAM allow three bounded calls without retry.
5. Confirm the owner-approved identity can use `Converse` and `bedrock:InvokeModel` under all applicable policies.

Local checks that can be performed safely without AWS access:

- Verify `LLM_PROVIDER=bedrock`, `BEDROCK_MODEL_ID=amazon.nova-lite-v1:0`, and `AWS_REGION=ap-southeast-2`.
- Verify `.env.example` contains only placeholders and `LLM_PROVIDER=mock`.
- Verify the offline runner has no provider construction, credential resolution, or AWS client in plan mode.

## Proposed least-privilege IAM policy

The existing application calls boto3 `bedrock-runtime.converse(...)`, which the Bedrock security model authorizes with `bedrock:InvokeModel`. It does not call Bedrock control-plane APIs, create resources, subscribe to Marketplace products, or stream output. A runtime identity needs no model-customization, marketplace-administration, resource-creation, or CloudTrail/CloudWatch/S3 administration actions.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeApprovedNovaLiteOnly",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": "arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0"
    }
  ]
}
```

This policy is proposed only and has not been created or attached. AWS control-plane and inference-profile resources are intentionally excluded: the implementation sends the direct model ID and makes no inference-profile call. If AWS Marketplace access is not automatically enabled for a particular account, a separate one-time account-administration decision may require marketplace activation permissions for the activating administrator. Those administration permissions are runtime-identity independent and must not be added to this proposed pilot policy.

If an organization policy, principal context, or AWS-model resource behavior requires an additional resource condition, the owner and IAM administrator must verify the exact resource ARN in AWS documentation or the console. Do not replace this policy with `bedrock:*`.

## Credential and local configuration audit

Boto3 supports the standard credential provider chain, including environment credentials, shared credentials/configuration and profiles, IAM role credentials, IAM Identity Center/SSO sources where configured, and other sources supported by the SDK. The application has no custom credential store and contains no Anthropic credential requirement.

The pilot runner's plan mode does not call `boto3.Session`, `get_credentials`, STS, or boto3 client construction. Live mode may resolve credentials only after all offline and explicit approvals/preflight checks pass. Provider exceptions deliberately return sanitized categories and do not include AWS messages, prompt text, or credential values. `.env.example` is placeholder-only; the project `.gitignore` excludes `.env`, `.env.*`, credential files, secrets, keys, and the AWS directory, while preserving `.env.example`.

Do not inspect or print secret values. For a future approved local pilot, prefer a short-lived credential source from the owner's normal federation/IAM Identity Center role workflow or another owner-approved assumed role. The exact identity and session duration require owner approval; long-lived access keys are not recommended.

## Data residency and invocation routing

The current implementation passes `amazon.nova-lite-v1:0` directly to Converse and creates the boto3 client with `region_name=ap-southeast-2`. It does not rewrite the model ID to `apac.amazon.nova-lite-v1:0` or any inference-profile ID. Therefore the configured code uses direct in-Region model routing, not geographic cross-Region inference.

AWS's regional guide says direct in-Region requests are processed within the specified Region for strict compliance. It also cautions that request metadata, service operations, and logging can have separate regional considerations. Selecting Sydney does not prove that every metadata, account-control, destination, support, or logging path is also confined to Sydney. Those aspects require account/logging review and must not be represented as established by direct model routing alone.

## Invocation logging and retention

The application does not enable Amazon Bedrock invocation logging and does not create CloudWatch Logs or S3 destinations. Bedrock invocation logging is AWS-account configuration, disabled by default according to the AWS documentation, and can capture full supported Converse request and response text. CloudTrail separately records Bedrock API activity and identity metadata; it is not the same as invocation-payload logging.

Existing application logging records selected diagnostics for analysis-output failures and safe provider categories. It is designed not to log prompt, resume, model response, tracebacks, or credentials, and tests cover secret/model text removal. SDK HTTP/debug logging must remain disabled. Account-level CloudWatch/S3 logging, destination encryption, access control, retention, deletion, and backups remain explicit owner decisions.

The conservative pilot posture is synthetic data only, no application prompt-body logging, no SDK debug logging, and no invocation-payload destination unless the owner explicitly approves CloudTrail/invocation logging and defines destination, encryption, access, retention, and deletion. Existing CloudTrail Event history or trails must be reviewed without changing account configuration.

## Bounded three-case pilot

The initial pilot is limited to these three cases, selected from the 18-case synthetic inventory:

| Case | Expected classification / evidence | Expected deterministic score | Recommendation characteristic |
|---|---|---:|---|
| `aws-services-professional` | AWS `full`; quote grounded in the selected synthetic resume. | 100 | No AWS gap recommendation. |
| `generic-ai-api` | AWS `missing`; evidence must be null because generic generative-AI API experience is not AWS evidence. | 0 | AWS-development gap recommendation. `missing` denotes absent supplied evidence, not that the candidate lacks AWS ability. |
| `bedrock-personal-project` | AWS `partial`; quote grounded in a personal-project-only synthetic resume. | 50 | Scope-limited AWS recommendation. |

Together these cases cover a positive match, missing AWS evidence, partial evidence, an unsupported match, recommendation behavior, and evidence provenance. Recommendation quality and evidence relevance still require independent human review. Complete coverage requires one primary invocation per case: **3 invocations for a complete run; maximum 3**. An early provider or budget failure can stop the run after fewer calls. Repeats and alternate-resume calls are excluded. The runner stops after the first failed call and does not retry.

Pilot limits and current non-executing preflight estimates (2026-12-01):

- Input estimate is calculated separately for the exact system prompt and serialized user prompt for each case. The runner uses `ceil(UTF-8 prompt bytes × 3/8)`, equivalent to a 1.5× safety margin over bytes/4. It currently estimates **2,293** tokens for `aws-services-professional`, **2,293** for `generic-ai-api`, and **2,288** for `bedrock-personal-project` (**6,874 total**). This is an approximate heuristic, not the Nova tokenizer. No verified Nova Lite tokenizer was found among the repository dependencies or installed local tokenizer packages. No AWS token-counting API was called.
- Input limits: **4,000 estimated tokens per case** and **8,000 estimated tokens aggregate**. The preflight blocks if any individual estimate or their aggregate exceeds those limits. A 1.5× margin is conservative, not a proven upper bound.
- Output: maximum **1,024 tokens per invocation**, **3,072 total**, enforced through the Converse request's `maxTokens`.
- Timeout: **60 seconds** for each connect and read timeout on the one permitted attempt. This is not a separate end-to-end deadline.
- Retry: **none** for the pilot (`total_max_attempts=1`); stop after the first failed case. The application provider also uses one SDK attempt for every Bedrock request.
- The current estimated cost is **$0.001207206**: estimated input cost `6,874 × $0.063 / 1,000,000 = $0.000433062`, plus maximum output cost `3,072 × $0.252 / 1,000,000 = $0.000774144`. Using the full 8,000-input / 3,072-output token budgets yields **$0.001278144**. The preflight enforces the configured $0.02 budget against both its estimate and token-limit cost calculation.
- The **US$0.02 is an estimate, not a guaranteed maximum AWS charge**. The approximate tokenizer can undercount actual Nova input tokens; post-response usage arrives after that invocation has already incurred charges, and AWS billing may include other applicable charges. Output `maxTokens` alone does not cap total spend. Actual input/output usage is reported from provider metadata when present; absent usage is `null`/unknown, never zero, and stops further calls. Actual token cost is reported only when usage is complete.
- Because no exact local tokenizer or true billing cap is available, the residual cost risk was explicitly accepted by the owner for this pilot only. Live execution still requires the separate `--cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK` gate together with all other approvals. That flag does not turn the estimate into a hard charge limit.

## Bedrock planning and explicit approval

Stage A is non-executing. It selects only the fixed three-case subset, validates provider/model/Region/pricing/budgets, reports per-case and aggregate token/cost estimates, and never resolves credentials or constructs a Bedrock Runtime client. With the local example's default `LLM_PROVIDER=mock`, it reports a blocker; to produce a plan for the selected settings, set only these process-local configuration values:

```powershell
$env:LLM_PROVIDER='bedrock'
$env:BEDROCK_MODEL_ID='amazon.nova-lite-v1:0'
$env:AWS_REGION='ap-southeast-2'
python scripts\evaluate_benchmark.py --mode bedrock --output bedrock-pilot-plan.json
```

Stage B is **not authorized or executed**. The residual cost risk is recorded as accepted for this bounded pilot only, but live execution still requires separate authorization. The owner must review the latest plan and AWS price, confirm model access/EULA/quota, and make decisions on data residency/routing, least-privilege IAM, credential source, invocation logging, retention, and evaluation acceptance thresholds. No AWS account state, IAM policy, credentials, or live model access was inspected. The runner requires all of:

- `LLM_PROVIDER=bedrock`; it never falls back to mock.
- Explicit `BEDROCK_MODEL_ID=amazon.nova-lite-v1:0` and `AWS_REGION=ap-southeast-2`.
- `--execute-live`, the exact confirmation `--confirmation APPROVE_BEDROCK_PILOT`, and the separately accepted cost-risk string `--cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK`.
- Exact-match `--approved-model-id` / `--approved-region` arguments, successful preflight limits, and credentials available from an owner-approved source.
- A plan within invocation/token/cost limits, and model/account access confirmed by the owner.

The live command shape below is documentation only, was **not executed**, and must not be used until the separate owner approvals and unresolved decisions above are completed:

```powershell
python scripts\evaluate_benchmark.py --mode bedrock --execute-live --confirmation APPROVE_BEDROCK_PILOT --cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK --approved-model-id $env:BEDROCK_MODEL_ID --approved-region $env:AWS_REGION --output bedrock-pilot-report.json
```

Plan mode sends no documents, resolves no credentials, and makes no AWS requests. Regression tests use mocked provider clients and a fake offline transport; no deployment or AWS resource creation is part of this pilot.

### AWS prerequisites and security controls

- Confirm model access/EULA, quota, the exact direct model ID and Region, and the selected model's current standard on-demand rates. Cross-Region inference is not enabled by this runner.
- Use only synthetic resumes and job descriptions. Do not place AWS credentials in the repository or reports. Prefer an approved short-lived role/profile or other short-lived Boto3 credential source.
- Grant only `bedrock:InvokeModel` scoped to the approved model resource, subject to the account's organization policies. Converse is authorized by this action. Do not grant resource-creation or broad Bedrock control-plane permissions for this pilot.
- Keep `.env` files excluded from Git; `.env.example` records the owner-selected model and Region, keeps `LLM_PROVIDER=mock`, and contains no credentials. Do not enable SDK HTTP/debug logging. Review account-level Bedrock invocation logging and its storage/access settings before approval.
- The API sends selected document text to AWS only when Bedrock is configured and an analysis request is made. Use synthetic inputs exclusively in this evaluation.

### Abort and rollback

Before any call, omit `--execute-live` or stop if Stage A lists any blocker. If a live run is approved and a call fails, usage becomes unreportable, or a token/cost limit is exceeded, the runner stops; do not rerun or resume without fresh owner approval. Retain the report for reconciliation. To return the application to local mode, set `LLM_PROVIDER=mock` and clear `AWS_REGION` / `BEDROCK_MODEL_ID`; no AWS resources were created by this workflow. Let short-lived credentials expire or revoke them through the owner's normal credential controls.

## Report interpretation

The report records the dataset and prompt hashes, Git revision/worktree state, selected model/Region, limits, invocation attempts/completions, actual token usage when returned, cost calculation, sanitized failures, and explicit independent-review fields. Compare the live output with the deterministic application baseline, inspect all classification mismatches, and review every evidence quote and recommendation. A `REVIEW_REQUIRED`, `BLOCKED`, provider/configuration error, unattempted case, or human-review-pending result is not a complete benchmark pass. A partial run is not automatically retried.

## Metrics and interpretation

| Metric | Definition and denominator |
|---|---|
| Automated case-check rate | Cases passing all automated checks / all executed live cases. This is not a full benchmark pass. |
| Fully reviewed case pass rate | Cases passing automated checks and independent evidence/recommendation/explanation review / all eligible executed cases. Not computed until reviewers record results. |
| Classification accuracy | Correct expected skill/classification pairs / all non-ambiguous expected pairs. |
| Precision | True positive full/partial assessments / all predicted full/partial assessments, including unsupported extra requirements as false positives. |
| Recall | True positive full/partial assessments / all expected full/partial assessments. Expected supported skills returned missing or omitted are false negatives. |
| False positives | Expected-missing or unlisted skills returned full/partial. The stricter demonstrated false-positive count is separately reported for expected-missing skills returned full. |
| Evidence provenance/quotation | Expected non-missing evidence references whose published quote resolves exactly within a selected resume chunk / expected non-missing evidence references. This verifies source grounding, not semantic relevance. |
| Evidence relevance | Independent human review against the case's rationale and relevance criteria; not inferred from valid provenance or quote overlap. |
| Recommendation quality | Independent human review for a concrete, evidence-supported gap. |
| Duplicate recommendation rate | Exact normalized duplicate recommendations or repeated development-skill suggestions / all recommendations. Human review is still needed for semantic duplicates. |
| Score accuracy | Live application percentage exactly equals the independently calculated, two-decimal expected score / executed live cases with a reported application score. This is not measured by deterministic arithmetic checks. |

Missing resume evidence is not proof that a candidate lacks a skill. Provenance, relevance, classification, explanation consistency, and recommendation quality are separate checks. Model-generated content is never the ground truth. Report counts and denominators alongside percentages, and do not infer generalization or statistical significance from 18 cases.

## Historical run report (2026-12-01)

Repository audit: branch `main`, HEAD `1f0e7da17be97764548b3302d82fe1fa82986437`, tracking `origin/main` with no ahead/behind commits. The initial worktree had 18 modified tracked files and 10 untracked entries, with no staged changes. All were treated as user-owned and preserved.

The non-executing Stage A plan was run with process-local settings `LLM_PROVIDER=bedrock`, `BEDROCK_MODEL_ID=amazon.nova-lite-v1:0`, and `AWS_REGION=ap-southeast-2`. It returned `PLAN_ONLY`, three selected cases, zero attempted/completed invocations, and `credential_check=NOT_PERFORMED_IN_PLAN_MODE`. Estimated input was 2,293 / 2,293 / 2,288 tokens by case (6,874 aggregate); estimated input/output cost was $0.000433062 / $0.000774144; preflight total was $0.001207206 and the 8,000-input/3,072-output token-budget calculation was $0.001278144. Neither estimate is a billing guarantee. The owner has accepted the residual cost risk for this bounded pilot only. Live execution remains blocked pending separate authorization and all account/data-handling decisions.

No AWS credentials were resolved, no AWS APIs or runtime endpoints were called, no AWS resources were created, and no real candidate data or live evaluation was used. Account model access, EULA acceptance, quota, IAM, credential source, residency/routing, invocation logging, retention, and acceptance thresholds remain unverified or undecided.

Deterministic score arithmetic: **18/18 pass (100%; arithmetic-only denominator)**. The backend, targeted pilot regression, frontend build, and diff-check results from this run are recorded in the acceptance table below. These checks do not constitute model-quality results.

| Case | Expected score arithmetic | Live Bedrock |
|---|---:|---|
| `angular-range-meets-floor` | PASS | NOT RUN |
| `angular-range-below-floor` | PASS | NOT RUN |
| `angular-version-unspecified` | PASS | NOT RUN |
| `aws-services-professional` | PASS | NOT RUN |
| `bedrock-personal-project` | PASS | NOT RUN |
| `generic-ai-api` | PASS | NOT RUN |
| `python-fastapi-professional` | PASS | NOT RUN |
| `python-fastapi-personal` | PASS | NOT RUN |
| `react-skills-list-only` | PASS | NOT RUN |
| `react-project-demonstrated` | PASS | NOT RUN |
| `repeated-technology-references` | PASS | NOT RUN |
| `similar-skill-meanings` | PASS | NOT RUN |
| `missing-required-skill` | PASS | NOT RUN |
| `preferred-requirement` | PASS | NOT RUN |
| `mixed-score` | PASS | NOT RUN |
| `multiple-similar-resumes` | PASS | NOT RUN |
| `long-resume-chunks` | PASS | NOT RUN |
| `duplicate-recommendations` | PASS | NOT RUN |

Classification confusion matrix: **NOT RUN** (zero live model classifications). Evidence source and quotation behavior has deterministic unit coverage, including invalid/cross-document references and same-chunk excerpts; live provenance counts and semantic relevance are **NOT RUN**. Recommendation tests cover normalized exact duplicates and removal of development suggestions for fully satisfied skills; synonym-level duplicate quality remains model-dependent and unmeasured. Expected scores are independently compared with the application implementation, with required/preferred weights 2/1 and match values 1/0.5/0 unchanged. The adjudicated `generic-ai-api` case now contributes to future classification denominators as an expected AWS `missing` result.

### Ground-truth issue and coverage limits

The `generic-ai-api` expected classification is adjudicated as `missing`. Its resume says only “generic generative AI API”; it names no AWS provider or service, while the job explicitly requires AWS cloud experience. The system must not infer AWS from generic API/backend work, Python, cloud terminology, or unrelated technologies. `missing` means no AWS evidence was supplied; it does not assert that the candidate lacks AWS ability. The previous `partial` expectation was inconsistent with the prompt's AWS-specific evidence rule and has been retained here as historical context, not as the active fixture expectation. This case is now included in classification metrics for future live runs.

### Expected-result history

| Date | Case | Expected result | Decision |
|---|---|---|---|
| 2026-12-01 (pre-adjudication) | `generic-ai-api` | AWS `partial` with evidence | Historical fixture value; inconsistent with the explicit AWS evidence rule. |
| 2026-12-01 (adjudicated) | `generic-ai-api` | AWS `missing`, no evidence | Active evaluation expectation based on the actual synthetic resume and job requirement; live execution still requires owner approval. |

The 18 cases are a small synthetic sample, not a representative resume population. Deterministic tests cover additional cases not represented in this live inventory, including malformed/fenced JSON, invalid evidence offsets, repeated analysis, document ownership, and score input validation. The long-resume scenario now spans multiple chunks, but real-model retrieval and consistency remain untested. Exact-string deduplication is not semantic deduplication. Relevance and explanation correctness require independent human review.

Proposed acceptance thresholds for owner approval before a future live run: 100% schema validity and evidence provenance; zero unsupported full assessments for explicit negative/AWS/Java controls; at least 90% classification accuracy on adjudicated cases; at least 90% independently reviewed evidence relevance and recommendation quality; and no exact duplicate recommendation in the benchmark. These are proposed gates, not measured results or statistical guarantees; the owner should approve or revise them and expand the sample before relying on aggregate rates.

## Acceptance status for the 2026-12-01 run

| Criterion | Status |
|---|---|
| Backend regression suite | PASS (162 passed; six deprecation warnings) |
| Deterministic benchmark score checks | PASS (18/18 arithmetic checks) |
| Bedrock planning / execution gate | PASS in offline regression tests; selected configuration reports `PLAN_ONLY`, zero invocations, and no credential resolution |
| Residual cost risk / hard billing cap | ACCEPTED for the three-call synthetic pilot only; $0.02 remains an estimate, not a guaranteed maximum AWS charge; this does not authorize live execution |
| Evidence quotation/provenance and ownership checks | PASS in deterministic tests; live quality NOT RUN |
| Generic AI/API interpreted as AWS experience | PASS in offline regression coverage; expected result is AWS `missing` |
| Independent score calculations and unchanged scoring semantics | PASS |
| Recommendation deduplication | PASS for covered exact duplicates; semantic quality NOT RUN |
| Frontend production build (`npm.cmd run build`) | PASS |
| `git diff --check` | PASS |
| Live Bedrock cases, classifications, false positives/negatives, repeated analysis, multi-resume isolation | NOT RUN; no execution authorized |
| Overall pilot readiness for separately authorized live run | BLOCKED by unresolved account/data-handling decisions and separate live authorization |

The subsequent 2026-12-01 worktree audit reported **163 backend tests passed** with six deprecation warnings. A 2026-12-02 offline revalidation also passed **163 tests** with six warnings and all 18 deterministic score-arithmetic checks. The 162-test result above remains the historical result of the earlier run, not the latest count.
