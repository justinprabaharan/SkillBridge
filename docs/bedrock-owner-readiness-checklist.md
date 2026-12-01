# AWS Bedrock Owner Readiness Checklist

**Purpose:** Manual, evidence-oriented readiness review before any future three-call synthetic Amazon Bedrock pilot. This checklist is read-only and does not authorize, enable, or execute AWS resources or model calls.

**Documentation review date:** 2026-12-01

**Repository and account evidence status:** No AWS account state, identity, model entitlement, quota, IAM permissions, credential values, logging configuration, billing eligibility, or live model access has been established by this repository. All account-specific items below remain **Not reviewed** until the owner records evidence.

## Status and evidence rules

- Use `[ ]` for review completed until the owner has actually checked the evidence. Do not mark any item verified by repository contents or public AWS documentation alone.
- Choose only **Not reviewed**, **Verified**, **Blocked**, or **Owner decision required**.
- Record only non-sensitive evidence: account type, environment label, region, model/lifecycle status, quota names, policy names, role names, destination names or ARN prefixes that do not expose secrets, retention values, and document locations.
- Do not record account IDs, access keys, secret keys, session tokens, passwords, screenshots containing credentials, policy documents containing secrets, or real candidate data.
- A public AWS documentation result is not account access. A console status is not proof of IAM, quota, billing, logging, or data-residence approval.
- No AWS API, CLI, SDK, credential, IAM, logging, billing, or resource action is authorized by this checklist.

---

## Already-approved pilot boundaries

The following owner decision is already recorded in [evaluation.md](evaluation.md) and is not to be changed:

- Model: `amazon.nova-lite-v1:0`
- Region: `ap-southeast-2` (Sydney)
- Exactly three fixed synthetic cases
- Maximum three invocations
- One invocation per case
- No retries
- Maximum 1,024 output tokens per invocation
- Aggregate output ceiling: 3,072 tokens
- Estimated budget: US$0.02
- The owner explicitly accepted that US$0.02 is an estimate, not a guaranteed maximum AWS charge

**Cost-risk acceptance is not authorization to execute live Bedrock calls.**

The following decisions remain separately gated:

- Live execution authorization
- Account access and EULA/payment confirmation
- IAM and credential approval
- Data-residency and logging decisions
- Retention and deletion decisions
- Independent evaluation acceptance thresholds

The repository execution gate remains closed. This checklist must not be used to open it.

### Important Free Plan and credits warning

AWS Free Plan status or promotional credits do not establish that Amazon Bedrock model access is enabled, that all prerequisites are satisfied, or that all pilot charges will be covered by credits. The owner must verify account-specific eligibility, applicable pricing, credit applicability, and billing conditions independently. Do not describe the pilot as free.

---

## A. AWS account and region

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | AWS Management Console > account menu (top-right) > **Account** or the account identity screen | Confirm the signed-in principal is the intended human/administrator and that the account is the intended AWS account. Do not copy or share account IDs or credentials. | Account menu and account identity screen identify an intended development/pilot account and principal. Sensitive identifiers are not stored here. | Approve or reject the account and identity for this pilot. | Account nickname/environment label, account role or ownership classification, no account ID |  | Not reviewed |
| [ ] | AWS Management Console > Region selector (top-right) | Confirm the selected Region is `ap-southeast-2` (Sydney) for the Bedrock review and intended execution environment. | Region selector visibly shows Asia Pacific (Sydney) / `ap-southeast-2`. | Approve the Region if the exact Sydney Region is required. | Selected Region and review date |  | Not reviewed |
| [ ] | AWS Management Console > account environment or organization documentation available to the owner | Confirm whether the account is development, test, or production and that the pilot is not using a production-only or enterprise account unexpectedly. | Environment classification is consistent with a synthetic-only development/test pilot. | Approve the account environment. | Environment name/label only |  | Not reviewed |
| [ ] | AWS Organizations console > Policies or IAM console > relevant role/user permissions, if the owner has access | Check visible SCPs, RCPs, or permission boundaries that restrict Bedrock, model access, billing, S3, CloudWatch Logs, or Region use. | Any applicable restriction is understood, with no unresolved deny that conflicts with the approved pilot. | Approve whether the account governance permits the proposed non-production synthetic pilot. | Policy type/name, affected action or Region at a non-sensitive level |  | Not reviewed |

**Account and region limitation:** A console login can establish the principal and region for the viewer, but it does not establish Bedrock access, quota, IAM availability, or data handling. Record no secret or account-specific identifier in this repository.

---

## B. Nova Lite model access

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | Amazon Bedrock console > **Model catalog** > search for Nova Lite | Confirm the model card/catalog entry for `amazon.nova-lite-v1:0` and inspect details. | Catalog entry identifies the exact model ID and the owner understands it is the approved target. | Approve the exact model ID. | Model ID, catalog display name |  | Not reviewed |
| [ ] | Amazon Bedrock console > Region selector + **Model catalog** | Confirm Nova Lite availability while Sydney / `ap-southeast-2` is selected. | Sydney shows the model as supported/available for direct in-Region invocation, or the owner records it as unavailable/blocked. | Approve only if the account and Region status are satisfactory. | Availability status and Region |  | Not reviewed |
| [ ] | Amazon Bedrock console > **Model catalog** > Nova Lite model details; compare with AWS Model Lifecycle documentation | Freshly inspect the lifecycle status and EOL information immediately before any future live execution. | Model lifecycle is shown as Active or a current status that permits and is approved for use. The recheck date is current. | Approve or block based on the fresh lifecycle status. | Lifecycle status, published date reviewed, source location |  | Not reviewed |
| [ ] | Amazon Bedrock console > **Model catalog** > Nova Lite details; review the linked AWS model-access documentation | Separate public regional availability from this account's ability to use Nova Lite. The **Model access** page under Bedrock configurations applies to AWS GovCloud (US), not universally to commercial Regions. | Public support in `ap-southeast-2` is recorded separately from account-specific access evidence; catalog presence alone is not proof of entitlement. | Approve account access only from account-specific evidence, or report blocked/unresolved. | Public regional status and separate account-specific status/source |  | Not reviewed |
| [ ] | Existing account/model status evidence available to the owner; do not invoke the model | Determine whether any model-specific first-use activation or subscription prerequisite applies and whether it is already satisfied. AWS Marketplace permissions are not a blanket requirement for Bedrock models: AWS says they apply to serverless models with a Marketplace product ID, and that Amazon-provider models have no Marketplace product keys. The Nova Lite model card identifies the provider as Amazon and does not list a Marketplace product ID. Current AWS documentation therefore establishes that `amazon.nova-lite-v1:0` does not use the Marketplace-based activation path. Do not infer that other account-level prerequisites are satisfied. | The Marketplace product-ID/activation path is confirmed from the linked official AWS sources. Other account-specific access prerequisites and their status are established separately without a model invocation; any discrepancy or uncertainty is recorded as unresolved. | Approve or block based on passive evidence; do not test activation by invoking the model. | Applicable prerequisite, status, evidence source, or unresolved limitation |  | Not reviewed |
| [ ] | Existing account/identity and administrator records; no permission changes | Identify which identity, if any, would handle any model-specific activation or administration, separately from the identity intended to execute the future three-call pilot. Nova Lite has no Marketplace-based activation path in current AWS documentation; verify any other prerequisite separately. | Activation, administration, and eventual runtime identities are distinguished. Do not assign Marketplace permissions for Nova Lite or presume administrative permissions belong on the runtime identity. | Owner identifies and approves the respective identities, or records any unresolved prerequisite. | Identity/role labels only and the applicable responsibility |  | Not reviewed |
| [ ] | Amazon Bedrock console > Nova Lite model details or provider terms/EULA link | Inspect model-specific terms and any EULA or access acknowledgement requiring acceptance. | The required terms status is approved/complete, or the owner explicitly decides the pilot is blocked. | Explicit owner/legal approval of EULA and terms, if required. | EULA/acknowledgement status, only non-sensitive terms name |  | Not reviewed |
| [ ] | Amazon Bedrock console > model access/account status; AWS Billing and Cost Management console > Payment methods or account billing context | Check for account-level restrictions, valid payment, or other indicated payment prerequisites. Check a Marketplace prerequisite only when the exact model has a Marketplace product ID; current AWS documentation says Nova Lite does not. | No unresolved account-level restriction, applicable prerequisite, or payment block is identified. | Approve only after owner verification of account eligibility and applicable billing conditions. | Status category, applicable prerequisite, billing/payment prerequisite status |  | Not reviewed |

**Lifecycle caveat:** The latest reviewed official model card reported Nova Lite `Active`, with **EOL no sooner than 2025-12-05**. That is a minimum-date statement under AWS's legacy lifecycle policy, not evidence that the model is at or beyond EOL. A fresh lifecycle check is required immediately before any future live execution.

**Access and first-use caveat:** AWS documents default/first-use access behavior for commercial Regions; the Bedrock **Model access** page is the GovCloud (US) procedure and is not a universal commercial-Region check. Public regional availability does not prove account-specific ability to use a model. Marketplace activation permissions are not required for every Bedrock model: AWS limits those permissions to serverless models with a Marketplace product ID and explicitly says Amazon-provider models have no Marketplace product keys. The [Nova Lite model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html) identifies the model as Amazon and lists `amazon.nova-lite-v1:0`; the [model-access documentation](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html#model-access-permissions) therefore establishes that this exact model does not use a Marketplace-based activation path. Do not recommend `aws-marketplace:Subscribe`, `aws-marketplace:Unsubscribe`, or `aws-marketplace:ViewSubscriptions` for Nova Lite. This does not establish Nova Lite's account-specific entitlement or prove that no other account prerequisite applies. If account evidence or updated official guidance conflicts, treat the path as unresolved and confirm it using the account's applicable official documentation or an authorized account administrator; do not infer entitlement.

**Read-only boundary:** First use may initiate a subscription for models with Marketplace product IDs; current AWS documentation says Nova Lite has no Marketplace-based activation path. Do not invoke Nova Lite, open a playground request, initiate a subscription, accept terms, or activate a model as part of this checklist. Verify any other applicable prerequisite from existing evidence and identify any responsible activation or administrator identity separately from the eventual runtime identity.

---

## C. Quotas and account restrictions

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | AWS Management Console > **Service Quotas** > AWS services > Amazon Bedrock, with Region `ap-southeast-2` | Inspect Bedrock service quotas in Sydney relevant to Invoke/Converse and Nova Lite. | Applicable quota names, Region, applied values, usage, and available headroom are visible and support one invocation per case. | Approve if three calls are within quota without pending restrictions. | Quota name, region, limit/usage category, no account ID |  | Not reviewed |
| [ ] | Amazon Bedrock console > model or quotas view > relevant model/regional throttling information | Determine whether the applicable limit is model-specific or shared across Bedrock, a region, or another scope. | Scope is identified and the owner understands whether one shared limit could affect the three-call run. | Approve or block if quota scope is uncertain or headroom is insufficient. | Model-specific/shared scope and applied restriction |  | Not reviewed |
| [ ] | AWS Console > **Service Quotas** > dashboard / requests, and any AWS support pending-request view visible to the owner | Check for pending quota requests, account restrictions, or approval delays. | No unresolved pending approval is required for the approved three-call pilot. | Explicit owner decision if a quota increase or exception is needed. | Pending status/category and request state |  | Not reviewed |

No quota increase or account modification is authorized by this checklist.

---

## D. IAM and least privilege

The proposed minimum permission for the existing non-streaming Converse implementation is:

- Action: `bedrock:InvokeModel`
- Resource: `arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0`

| Permission category | Purpose |
|---|---|
| Runtime permission | Invoke the approved model using the existing non-streaming Converse implementation: `bedrock:InvokeModel` on `arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0`. |
| First-use activation | AWS Marketplace permissions apply only when the specific serverless model has a Marketplace product ID. Current AWS documentation says Amazon-provider models have no Marketplace product keys, so these permissions are not required for Nova Lite's activation path. Do not recommend `aws-marketplace:Subscribe`, `aws-marketplace:Unsubscribe`, or `aws-marketplace:ViewSubscriptions` for this model or add them to its runtime identity. Verify any other account/model prerequisite separately with official AWS guidance or an authorized account administrator. |
| Administrative permissions | Permissions an administrator uses to manage access or complete activation prerequisites. They are not automatically granted to the runtime identity; do not recommend broad administrative permissions. |

The owner should identify which identity, if any, is responsible for first-use activation or administration and which identity will eventually execute the three-call pilot. Keep activation, administration, and runtime permissions separate; do not assume an administrator action or Marketplace permission is needed for Nova Lite. Any other account-specific prerequisite must be established separately. Keep runtime permissions narrowly scoped. Do not recommend or add `bedrock:*`. Streaming, if introduced later, may require `bedrock:InvokeModelWithResponseStream`, but it is excluded from the current implementation.

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | AWS IAM console > **Roles** or **Users** > intended human/federated role or identity | Identify separately the identity that would eventually execute the pilot and the identity, if any, that would handle first-use activation or administration. | Intended runtime principal and any activation/administrator principal are distinguished; temporary credentials are preferred for runtime, with no unexpected long-lived user. | Approve the respective identities or record the unresolved activation responsibility. | Role/user or federation source labels and their responsibilities; no secrets |  | Not reviewed |
| [ ] | IAM console > selected role/user > **Permissions** / attached policies | Inspect attached identity policies for `bedrock:InvokeModel` and the exact foundation-model resource ARN. | The permission is visible and scoped to the approved model/resource, or the owner records it absent/blocking. | Approve least privilege or identify a required policy change for a later separate authorization. | Policy names and resource scope category |  | Not reviewed |
| [ ] | IAM console > selected role/user > **Permissions boundary**; AWS Organizations console > SCPs for the account/OU | Review permission boundaries and relevant SCP restrictions. | Boundaries/SCPs allow the exact action and resource; no unresolved deny or missing allow is found. | Approve the effective permissions or block. | Boundary name/SCP name and allow/deny finding at a non-sensitive level |  | Not reviewed |
| [ ] | IAM console > Policy simulator or administrator-visible effective-permissions view, if already available | Review whether the proposed permission is actually available to the intended identity after all policy types are considered. | An IAM administrator confirms the effective access or a blocker is explicitly documented. | Explicit IAM administrator/owner approval. | Effective permission result, simulator/evidence source |  | Not reviewed |

No IAM role, policy, user, access key, permission, or permission-boundary modification is authorized here.

---

## E. Credential approach

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | IAM Identity Center console or the owner's normal federation/SSO workflow; AWS IAM > Roles for intended assumed role | Confirm the future approach will prefer short-lived federated or assumed-role credentials and avoid long-lived access keys where practical. | The proposed source is federation/IAM Identity Center or another approved assumed-role workflow. | Approve the credential source; reject long-lived key usage if unsuitable. | Federation provider/role source name, credential lifetime class |  | Not reviewed |
| [ ] | Repository/local configuration review only; do not view or print credential values | Confirm the application would rely on the standard AWS SDK/Boto3 credential-provider chain and that no credentials are written to source or `.env.example`. | Configuration references region/model only; provider-chain behavior is known; `.gitignore` protects environment/credential files. | Approve credential-chain approach. | Configuration files reviewed and finding |  | Not reviewed |
| [ ] | AWS console role/session context or administrator metadata, without opening credential detail values | Verify that the intended role/session is temporary and belongs to the intended environment. | Session/role classification is identifiable without exposing secret material. | Approve temporary credential approach. | Session/role type and intended environment |  | Not reviewed |

Never place credentials in source code, documentation, screenshots, or committed files. The owner may review intended credential configuration by file names and setting names, not by resolving or displaying credential values.

The following actions are prohibited for this checklist: `aws configure`; `aws sts get-caller-identity`; credential-provider or SDK calls; reading, printing, copying, or exposing credential values; and creating, rotating, or modifying credentials.

---

## F. Data residency and inference routing

The current intended configuration is:

- Model ID: `amazon.nova-lite-v1:0`
- Region: `ap-southeast-2`
- Direct in-Region invocation
- No cross-region inference profile configured

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | Repository configuration and execution environment review; Amazon Bedrock console model invocation context | Verify the actual configured model ID, not only a public example or plan output. | `amazon.nova-lite-v1:0` is configured exactly and no alternate model ID is substituted. | Approve the exact model ID. | Model ID source and match result |  | Not reviewed |
| [ ] | AWS Management Console Region selector + application/deployment environment review | Verify that the console and future execution environment are both set to `ap-southeast-2`. | Both region references match Sydney / `ap-southeast-2`. | Approve the Region. | Region in console and execution environment |  | Not reviewed |
| [ ] | Amazon Bedrock console model/inference configuration and application code/configuration review | Check whether an inference profile is used or selected. | Direct model ID is used and no cross-region inference profile is configured. | Approve direct in-Region invocation or block. | Direct model ID/no inference profile, or identified profile |  | Not reviewed |
| [ ] | AWS account architecture and relevant Bedrock/organization documentation | Review implications if cross-region routing were introduced or is unexpectedly present. | Cross-region processing risks are understood and none are present in the approved path. | Explicitly approve or reject any cross-region behavior. | Routing result and cross-region finding |  | Not reviewed |
| [ ] | AWS CloudWatch, S3, support, account, and application architecture review as applicable | Inspect separate data-location considerations for metadata, logs, support systems, destinations, and associated services. | Each relevant associated service/location is identified; owner does not assume Sydney coverage from the model Region alone. | Approve associated data locations or block pilot. | Service names and Region/location finding |  | Not reviewed |

Selecting Sydney does not guarantee that every related data-processing or logging path stays in Sydney. It does not establish the location of metadata, support systems, application infrastructure, or future logging destinations.

---

## G. Bedrock invocation logging

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | Amazon Bedrock console > **Settings** > **Model invocation logging** | Inspect whether invocation logging is enabled in the Sydney account context. | Enabled/disabled status and logging configuration are clearly identified. | Decide whether logging remains disabled for the synthetic pilot. | Enabled/disabled status |  | Not reviewed |
| [ ] | Bedrock **Settings** > **Model invocation logging**; CloudWatch console > **Log groups** | Inspect the CloudWatch Logs destination, log group, and delivery status if configured. | Destination name/status is understood, including whether request/response text is selected. | Approve, keep disabled, or block pending governance review. | Log group name, region, text capture status |  | Not reviewed |
| [ ] | Bedrock **Settings** > **Model invocation logging**; S3 console > **Buckets** | Inspect the S3 destination and whether it is in the same account/Region context. | S3 destination, prefix, and delivery status are visible or there is no destination. | Approve or keep logging disabled. | Bucket/prefix category, Region, no sensitive values |  | Not reviewed |
| [ ] | Bedrock invocation logging configuration and CloudWatch/S3 access review | Determine whether request and response bodies or text modalities are captured. | Capture settings are understood and full Converse request/response risk is explicitly addressed. | Owner decision on text-body capture. | Captured modalities/body setting |  | Not reviewed |
| [ ] | CloudWatch console > log group > encryption; S3 console > bucket > **Properties** > encryption | Inspect destination encryption configuration and key ownership. | Encryption type and key ownership are identified for each destination. | Approve encryption/key ownership or block. | AWS-managed/KMS type and key owner category |  | Not reviewed |
| [ ] | CloudWatch log group permissions; S3 bucket policy, IAM, and public-access settings | Inspect who can read, modify, export, or delete logged content. | Access is limited to intended administrators/operators with no public or unintended access. | Approve access-control boundaries or block. | Principal/policy category and public access result |  | Not reviewed |
| [ ] | CloudWatch log group > retention settings; S3 bucket > lifecycle and deletion configuration | Inspect retention and deletion/lifecycle settings. | Retention periods and lifecycle/deletion behavior are understood and acceptable. | Explicit owner decision on retention/deletion. | Retention period and lifecycle status |  | Not reviewed |
| [ ] | Owner retention/privacy review for synthetic and future data | Assess unintended retention risk for synthetic prompts or future personal data. | Risk is understood; synthetic pilot uses no real candidate/personal data. | Decide whether logging remains disabled and define future PII handling. | Approved retention policy or explicit disabled status |  | Not reviewed |

**Critical warning:** Converse request and response bodies may be captured if Amazon Bedrock invocation logging is enabled. Do not enable, disable, or modify invocation logging while completing this checklist.

---

## H. CloudTrail and application logging

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | CloudTrail console > **Event history** and existing **Trails** | Inspect existing CloudTrail management-event visibility for the expected Converse API activity and the trail's Region/event configuration. | Event history is checked for visible Converse events; existing trail configuration is reviewed separately for management-event selection, Region scope, and ongoing delivery. Any gaps are identified. A trail's existence alone is not proof that all Bedrock activity is covered. | Owner/admin decision on audit visibility; no logging changes are authorized here. | Existing Converse event visibility, trail scope, and any identified gap |  | Not reviewed |
| [ ] | CloudTrail console > event details for an existing Amazon Bedrock event, if any | Distinguish management events from data events for the Bedrock operations in scope. Converse and InvokeModel are management events; other operations can use different categories, including data events. | The owner understands management events are logged by default, while data events are often not logged by default and require appropriate existing coverage. | Approve the evidence approach or record gaps; do not change selectors. | Event names/categories and existing coverage reviewed |  | Not reviewed |
| [ ] | CloudWatch console > **Log groups** for application and provider logs | Inspect application error logging and retention. | Logs contain safe categories only and do not intentionally contain prompts, responses, or credentials. | Owner decision on application log retention/exposure. | Log group names and sanitized-error finding |  | Not reviewed |
| [ ] | Local application logging/configuration review | Inspect provider error handling and SDK/debug settings for prompt/response/secret exposure. | Sanitized provider failures are used; SDK HTTP/debug logging is disabled; no credential/prompt/response logging path is intentionally enabled. | Approve application logging posture. | Source files/config settings reviewed |  | Not reviewed |
| [ ] | AWS and application log access review | Determine who can access CloudTrail, invocation, and application log destinations. | Access boundaries are explicit and align with least privilege. | Approve access scope or block. | Destination and audience category |  | Not reviewed |

Keep these three categories separate:

- **CloudTrail API activity:** CloudTrail records management/API activity and may identify who called Bedrock and when. Converse and InvokeModel API activity is logged as management events. Other Bedrock operations may use different event categories, including data events; data events are often high-volume and are not logged by default in the same way as management events. Inspect existing management-event visibility for the expected Converse activity and do not assume a trail means all Bedrock operations are visible.
- **Bedrock invocation-payload logging:** This is separate from CloudTrail API events. Do not assume CloudTrail contains full model request or response payloads; inspect invocation-payload logging separately.
- **Application/provider logs:** These may expose application errors or, if misconfigured, prompts, responses, or credentials.

The application should not intentionally log prompts, responses, or credentials through its existing sanitized error-handling paths.

Do not enable additional event collection, change CloudTrail selectors, create trails, or modify CloudTrail, CloudWatch, or application logging settings.

---

## I. Retention, deletion, and access governance

| Review completed | AWS Console location | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | Bedrock invocation logging destination review | Decide the invocation-log retention period. | A documented retention period is approved or logging remains disabled. | **Owner decision required** | Period/disabled status |  | Owner decision required |
| [ ] | CloudWatch console > log group retention | Decide CloudWatch retention for application and invocation logs. | Retention setting is reviewed and approved for the pilot. | **Owner decision required** | Retention period |  | Owner decision required |
| [ ] | S3 console > lifecycle rules and deletion policy | Decide S3 lifecycle, deletion, versioning, and backup handling. | Lifecycle/deletion behavior is explicit. | **Owner decision required** | Lifecycle rule category and deletion status |  | Owner decision required |
| [ ] | KMS/S3/CloudWatch encryption review | Decide encryption mode and key ownership. | Encryption and key administration responsibility are documented. | **Owner decision required** | AWS-managed/customer-managed KMS class and owner |  | Owner decision required |
| [ ] | IAM/S3/CloudWatch access review | Decide access-control boundaries for log evidence and administrators. | Only approved identities and roles can access the destinations. | **Owner decision required** | Intended audience/role category |  | Owner decision required |
| [ ] | Audit evidence and ticket/document repository | Decide what non-sensitive audit evidence is retained and where. | Evidence location excludes secrets and account-sensitive identifiers. | **Owner decision required** | Evidence location and filename/category |  | Owner decision required |
| [ ] | Bedrock invocation logging configuration | Decide whether logging should remain disabled for the three-call synthetic pilot. | Logging remains disabled or an explicit separate owner decision is recorded. | **Owner decision required** | Disabled/approved status |  | Owner decision required |
| [ ] | Privacy/product governance review | Decide future handling of real candidate resumes and personal information. | Future PII processing is separately approved or prohibited; the synthetic pilot remains the only approved scope. | **Owner decision required** | Synthetic-only/future PII decision |  | Owner decision required |

**Synthetic-pilot approval does not approve production personal-data processing.** Real resumes or other personal data require separate consent, legal/privacy, retention, encryption, access, and deletion decisions.

---

## J. Live execution gate review

| Review completed | AWS Console location / repository evidence | What to inspect | Expected evidence | Owner decision | Evidence to record | Review date | Status |
|---|---|---|---|---|---|---|---|
| [ ] | [evaluation.md](evaluation.md) and [production-readiness.md](production-readiness.md) | Confirm the existing execution gate is unchanged and remains closed. | Documentation states live execution remains blocked until separate authorization and prerequisites are approved. | No change authorized; live gate remains closed unless separately re-gated. | Gate finding and source document |  | Not reviewed |
| [ ] | Independent owner/evaluator decision record | Confirm separate live authorization, account access, IAM, credentials, data residency, logging, retention, and evaluation thresholds are all approved. | All separate gate items have explicit evidence and approval. | Live authorization is only an owner/evaluator decision outside this checklist. | Approval references, no sensitive data |  | Owner decision required |
| [ ] | Bedrock benchmark runner in plan mode only | Confirm a complete future plan reports the exact model, Region, three cases, no retries, 1,024 tokens/case, and 3,072 aggregate ceiling. | A non-executing plan preserves all existing limits. | Approve bounded plan or report mismatch. | Plan output location and summary |  | Not reviewed |

---

## Official AWS documentation reviewed

Review date: **2026-12-01**

Use these current official sources for this readiness checklist:

- [Amazon Nova Lite model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html)
- [Amazon Bedrock model lifecycle](https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle.html)
- [Regional availability by models](https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html)
- [Request access to models](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html)
- [Identity and access management for Amazon Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/security-iam.html)
- [Monitor model invocation using CloudWatch Logs and Amazon S3](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html)
- [Monitor Amazon Bedrock API calls using CloudTrail](https://docs.aws.amazon.com/bedrock/latest/userguide/logging-using-cloudtrail.html)
- [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)

Documentation findings used for this checklist:

- Nova Lite model card lists `amazon.nova-lite-v1:0`, Active lifecycle status, Converse support, 300K context, 10K maximum output, and direct/geo/global endpoint routing information.
- The Nova Lite model card lists direct in-Region availability in `ap-southeast-2` (Sydney); this public availability does not establish account-specific access.
- The model card's “EOL no sooner than” date is a minimum-date statement, not a confirmation that EOL has occurred.
- Direct in-Region invocation and geographic cross-region inference are distinct. The approved pilot configuration is direct in-Region, but selecting Sydney does not establish that every associated service/logging path is Sydney-only.
- Commercial Region model access may differ from public availability and account-specific access prerequisites.
- In commercial Regions, the Bedrock **Model access** page is not the universal access procedure. AWS model-access documentation says Marketplace permissions apply to serverless models with a Marketplace product ID and that Amazon-provider models have no Marketplace product keys. Together with the Nova Lite model card identifying Amazon as the provider and listing no Marketplace product ID, this establishes that `amazon.nova-lite-v1:0` has no Marketplace-based activation path. It does not establish this account's entitlement or any other account-specific prerequisite.
- `bedrock:InvokeModel` authorizes Converse and the existing implementation is non-streaming.
- Invocation logging is disabled by default and may capture full supported request/response data for Converse.
- Converse and InvokeModel are CloudTrail management events; other Bedrock operations may use data events, which are often not logged by default. CloudTrail API activity, invocation-payload logging, and application/provider logs are distinct.

AWS documentation and console behavior can change. Recheck the model card, lifecycle status, regional compatibility, model access, IAM, quotas, pricing, logging, and retention immediately before any future live execution.

## Documentation limitations

- This is a manual checklist, not a validation of account state.
- AWS Console navigation labels can vary by console version and permissions.
- Public AWS documentation establishes service behavior, not account-specific entitlement or effective IAM.
- AWS documentation establishes that Nova Lite has no Marketplace-based activation path, but it does not establish this account's Nova Lite entitlement or whether another account-specific prerequisite applies. Verify account status through applicable official documentation or an authorized account administrator; do not test by invoking the model.
- No account-specific console session, AWS API response, billing record, quota record, IAM policy evaluation, or logging configuration was inspected.
- No live AWS CLI, SDK, STS, Bedrock, credential resolution, or resource-modification action was performed.
