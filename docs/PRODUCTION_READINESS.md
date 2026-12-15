# SkillBridge AI — Production Readiness Assessment

> **Historical assessment — 2026-12-14, commit `b40f004`.** This assessment is
> dated and preserved for its readiness judgment and open blockers. A number of
> delivery/CI statements were superseded by the 2026-12-15 engineering quality
> pass: the workflow now has five jobs (offline backend, PostgreSQL/Redis
> integration with migrations and zero-skip guard, frontend including
> lint/typecheck, Docker build/smoke/non-root checks, and `pip-audit`/`npm
> audit`/gitleaks); the backend image health check now uses `/api/ready`;
> dependency advisories were upgraded and cleared; and the frontend test suite
> grew from 28 to 36 and then 39 tests after follow-up UI fixes. Current verified
> details and commands are in [README.md](../README.md),
> [ENGINEERING_QUALITY_REVIEW.md](ENGINEERING_QUALITY_REVIEW.md), and
> [CI_CD.md](CI_CD.md). The verdict **not production-ready** still stands because
> hosted OIDC, deployment, load/soak, backups, observability, and human quality
> evaluation remain open.

**Assessment date:** 2026-12-14  
**Revision assessed:** `b40f00454fea1201e8453b95c11c7cd5443042bf` (`main`) plus the
uncommitted evaluation-harness changes described in §8  
**Environment:** local Windows development machine, repository `.venv` (Python
3.13.3), Node 22.12.0, Docker 29.10.1, Chrome 158  
**Verdict:** **Not production-ready.** This is an engineering prototype with real
provider integration and good automated coverage. No production deployment,
hosted identity-provider login, load test, backup/restore drill, or observability
stack was exercised for this assessment.

> Evidence rule: "verified" below means the behavior was executed in this
> assessment against a real local service or the real Bedrock API. It does not
> mean it was verified on deployed AWS infrastructure. "Implemented" means the
> code/asset exists and was inspected; it is not a deployment claim.

---

## 1. Readiness matrix

| # | Requirement | Classification | Evidence and limitation |
| --- | --- | --- | --- |
| 1 | AWS deployment configuration | **Implemented, unverified** | `deploy/aws/` contains preflight, provision, deploy, rollback, cleanup, status scripts plus a CloudFormation template and CloudFront/TLS procedure. Compose and Caddy assets were inspected. Nothing was provisioned or deployed; no AWS state was changed in this assessment. |
| 2 | Secrets and credential management | **Partially implemented** | Deploy assets render `/opt/skillbridge/.env` from SSM `SecureString` parameters and keep file mode 600 (`deploy/aws/render-env.sh`). Local runs used the `skillbridge-dev` profile. `deploy/.env` is git-ignored. Gaps: static `AWS_ACCESS_KEY_ID`/`SECRET_ACCESS_KEY` are still accepted by the Compose file, there is no rotation procedure, and no evidence of parameter-policy or KMS configuration beyond the template. At assessment time there was no secret scanner in CI; the 2026-12-15 quality pass added a gitleaks working-tree scan to CI. |
| 3 | Authentication and authorization | **Partially implemented; owner isolation verified locally** | Every document/analysis/chat route resolves an owner and SQL queries are owner-scoped; cross-owner access returns non-enumerating 404s in tests. Loopback-only development identity is rejected when forwarding headers are present and is disabled outside development/test. Hosted user authentication was not exercised. |
| 4 | OIDC/JWKS verification | **Implemented, unit-tested, not live-verified** | `app/auth.py` verifies asymmetric signature, algorithm allowlist, issuer, audience (or Cognito `client_id`), expiry/not-before/issued-at with leeway, token type, and uses a TTL JWKS cache with one throttled rotation refetch. `HS*`/`none` are rejected and production startup requires HTTPS issuer/JWKS. All tests use a mock JWKS; no hosted IdP was reached. |
| 5 | PostgreSQL connection handling and migrations | **Implemented and verified locally** | Real `pgvector/pgvector` PostgreSQL 17 on 5434/5435. `alembic upgrade head` applied both revisions to a fresh database. Engine uses `pool_pre_ping`, bounded pool/overflow/timeout/recycle. Full suite with integration services: **808 passed**. Exact-scan vector search (`<=>` ordering) has no ANN index. Migrations are forward-only. |
| 6 | Redis rate limiting and failure behavior | **Implemented and verified locally** | Atomic Lua sliding window using the Redis server clock; per-user and per-IP categories. Store failure raises 503 and fails closed; readiness pings Redis; production refuses to start without Redis. Integration tests passed against real Redis 7; no load or multi-instance test was run. |
| 7 | Health and readiness endpoints | **Implemented and verified locally** | `/api/health` (liveness) and `/api/ready` (DB readiness plus Redis ping) returned 200 in the live run. At assessment time the image healthcheck used `/api/health`; the 2026-12-15 quality pass changed it to `/api/ready` to match Compose and deploy scripts. Not verified behind Caddy/CloudFront or as an orchestrator probe. |
| 8 | Structured logging and sensitive-data redaction | **Partially implemented** | `SensitiveDataFilter` redacts bearer tokens, JWTs, and secret query parameters on root/uvicorn/app loggers. Provider logs carry request ID, model ID, outcome, latency, and token metadata without prompt text. Gaps: logs are plain text, not JSON; there is no application request-ID/correlation middleware, no per-request duration/status log of our own, and no tested guarantee for every third-party logger. |
| 9 | Metrics and distributed tracing | **Not implemented** | No metrics endpoint, counters/histograms, OpenTelemetry/ADOT tracing, dashboards, or alerting. Only CloudWatch log shipping is described in deployment assets. Cost attribution is limited to bounded pilot scripts, not runtime telemetry. |
| 10 | Error handling and retry behavior | **Partially implemented** | Provider errors, invalid JSON, invalid citations, and ungrounded claims map to sanitized `502`s; storage/retrieval failures map to `503`; unexpected errors to a generic `500`. No mock fallback exists. A **bounded one-shot repair** now runs for rejected chat generations and for analysis JSON-syntax failures: same evidence, re-validated, original failure logged, repair tokens/latency logged, sanitized error if it fails. Transport/provider errors still have no retry, backoff, circuit breaker, or dead-letter path. Final live verifier: 4/4 first-try chat successes and 0 rejections; earlier session still recorded 6 rejections. See `LIVE_RELIABILITY_REMEDIATION.md`. |
| 11 | File upload security | **Implemented and verified by tests** | Extension allowlist (PDF/DOCX/TXT), byte-size ceiling, PDF page cap, DOCX archive entry/size/expanded-size caps, extracted-character cap, filename normalization, request-size middleware for chunked bodies, and text-only extraction. No malware/AV scanning, content-type sniffing beyond the extension checks, or PDF JavaScript/exploit inspection. |
| 12 | Database backup and recovery | **Not implemented** | No `pg_dump`/restore script, scheduled snapshot, retention policy, RPO/RTO target, or restore drill. Deployment assets use an encrypted EBS volume and the README says to restore from a snapshot if a rollback crosses a destructive migration, but that is a manual statement, not an implemented or tested procedure. |
| 13 | Docker production configuration | **Implemented; local stack verified 2026-12-15** | Multi-stage backend runs as non-root UID 10001 with read-only root, tmpfs `/tmp`, `no-new-privileges`, memory limit, and a healthcheck; frontend runs as non-root UID 101 in `nginx-unprivileged`; migrations run as a one-shot service; Caddy terminates TLS with HSTS. Built, started, health-checked, persisted across restarts, and tested with real PostgreSQL/pgvector and Redis locally. AWS deployment remains unverified; images are tag-pinned but not digest-pinned, with no image scan, SBOM, or signature verification. See `DOCKER_DEPLOYMENT.md`. |
| 14 | CI/CD and deployment automation | **Partially implemented** | At assessment time `.github/workflows/ci.yml` ran Ruff, mypy, offline pytest, and the three deterministic evaluation scripts plus frontend tests/build. The 2026-12-15 quality pass expanded it to five jobs covering PostgreSQL/Redis integration with migrations and zero-skip guard, frontend lint/typecheck, Docker builds/smoke/non-root checks, and `pip-audit`/`npm audit`/gitleaks. It still does **not** run live provider smoke tests or any deployment job. Deploy/rollback automation exists as reviewed scripts requiring manual approval; it was not executed. |
| 15 | Load and concurrency behavior | **Not implemented** | No load, soak, stress, or concurrency test. Analysis and upload-time embedding are synchronous in the request path (one Bedrock request per chunk); timeouts, quotas, pgvector exact-scan latency at scale, and multi-worker rate-limit behavior are unmeasured. |

---

## 2. Security gaps

Ordered by what would block a real deployment:

1. **No hosted identity-provider verification.** OIDC/JWKS code paths are unit-tested
   against mock keys only. Cognito/Google sign-in, token rotation, and real-user
   authorization were never exercised. Do not claim end-to-end authentication.
2. **Development identity remains a code path.** It is loopback-only and disabled
   outside development/test, and production startup rejects
   `DEVELOPMENT_IDENTITY_ENABLED=true`. Still, any accidental
   `ENVIRONMENT` change weakens the trust model; deployment procedure must prove
   the value.
3. **No prompt-injection measurement.** Both documents are framed as untrusted
   data and the chat prompt is defensive, but adversarial live testing was not
   performed.
4. **Citation checks are membership checks, not entailment.** A cited chunk can
   still be topically related without supporting the claim. The evaluator now adds
   a deterministic lexical-support check, which is weaker than semantic
   entailment; human review is still required.
5. **No malware/content inspection for uploads.** Type/size/zip-bomb guards exist,
   but files are not scanned.
6. **Secret handling is procedural.** SSM SecureString rendering and mode 600 are
   good, but rotation and least-privilege IAM verification are absent, and
   Compose still accepts static AWS keys. A gitleaks working-tree secret scan was
   added to CI by the later 2026-12-15 quality pass (the assessment itself was
   dated 2026-12-14).
7. **Image supply-chain management is incomplete.** Dependency audits
   (`pip-audit`, `npm audit`) were added by the later 2026-12-15 quality pass,
   but there is still no container image scan, SBOM, or digest pinning.
8. **No penetration test, WAF, or abuse-rate validation.** Rate limiting is
   implemented but not tested under adversarial or distributed load.
9. **No tenant/plan isolation or cost guard.** Any authenticated owner can trigger
   paid provider calls; production budget enforcement is not implemented.

---

## 3. Operational gaps

1. **No observability.** No metrics, tracing, dashboards, SLOs, or alerts. A 502
   spike from provider output failures would be visible only in logs.
2. **No backup/restore automation or drill.** Backups are mentioned, not
   implemented. RPO/RTO are undefined.
3. **No load/soak evidence and no ANN index.** Vector search is an exact scan over
   all owner-visible chunks. Fine for pilot-sized data, unproven at scale.
4. **Synchronous provider work.** Long analyses and one embedding request per
   chunk are served inline; there is no queue, worker, or retry/repair job.
5. **Structured-output repair is narrow and newly added.** At assessment time
   one bad JSON response or citation set simply failed the request (the live
   session produced 6 such rejections). The later reliability pass implemented a
   bounded one-shot repair for repairable chat and analysis JSON-syntax failures
   (see §1 item 10 and [LIVE_RELIABILITY_REMEDIATION.md](LIVE_RELIABILITY_REMEDIATION.md));
   transport/provider retries/backoff and repair success-rate measurement remain
   open.
6. **No deployed-environment verification.** TLS via Caddy/CloudFront, DNS,
   migrations during deploy, rollback safety, and instance-role Bedrock access are
   procedural only.
7. **No capacity or cost model.** Model prices in the pilot script are a point-in-
   time check; no runtime budget guard or per-tenant attribution exists.
8. **No log retention/PII policy beyond redaction.** Document text is not logged
   in observed paths, but retention, access control, and deletion of provider logs
   are unspecified.

---

## 4. Deployment prerequisites

Before any production claim, all of the following must be true and evidenced:

- AWS account/model access approved for `amazon.nova-lite-v1:0` and
  `amazon.titan-embed-text-v2:0` in the chosen region, with quotas and data-
  residency sign-off.
- Cost approval for the EC2/EBS/CloudFront estimate produced by
  `deploy/aws/preflight.sh`; the $0.02 pilot budget is not a production cap.
- A hosted OIDC/Cognito client (HTTPS issuer, JWKS URI, client ID, exact callback
  and logout URLs) and a completed browser sign-in/sign-out/token-refresh test.
- `ENVIRONMENT=production`, `DEVELOPMENT_IDENTITY_ENABLED=false`,
  `DOCUMENT_STORE=postgres`, `RETRIEVAL_MODE=hybrid`,
  `EMBEDDING_LIVE_EXECUTION_ENABLED=true`, `LLM_PROVIDER=bedrock`, a positive rate
  limit in every category, Redis configured, and an explicit HTTPS CORS allowlist
  — all enforced by `validate_production_settings` and unit-tested.
- PostgreSQL reachable with migrations applied by the one-shot `migrate` service,
  and a tested backup/restore procedure with retention.
- Secrets in SSM `SecureString` with least-privilege instance-role access; no
  static keys in the environment or image.
- TLS termination, HSTS, trusted-proxy allowlist, and `/api/health` +
  `/api/ready` verified through the public hostname.
- Log aggregation with alerting on 5xx rate, provider rejection rate, latency, and
  database/Redis availability.
- A load/concurrency result at the expected user count and a documented scaling
  plan for embeddings/analysis and vector search.
- A human-reviewed quality sample for classification, evidence relevance,
  recommendations, and abstention behavior.

---

## 5. Remaining blockers

| Blocker | Severity | Why it blocks production |
| --- | --- | --- |
| Hosted OIDC/Google login never exercised | High | No evidence that real users can authenticate or that token rotation works |
| AWS stack never deployed or verified | High | Provisioning, TLS, migrations, health, rollback, and instance-role Bedrock are untested |
| Live structured-output and citation reliability | Medium (improved, still residual) | The original session rejected 6 of 8 chat generations. Root causes were fixed (analysis chunk-ID namespace, fenced JSON, repair schema) and the final verifier recorded 4/4 first-try successes. Residual: provider nondeterminism, unmeasured repair success rate, conflicting-evidence handling, and analysis invalid JSON (repair implemented, not live-triggered) |
| No human quality evaluation | High | Classification, evidence relevance, recommendation quality, and abstention are not independently measured |
| No load/soak/concurrency test | High | Timeout, quota, exact-scan, and multi-worker behavior are unknown |
| No backup/restore automation or drill | High | Data-loss recovery is unproven |
| No metrics/tracing/alerting | Medium | Failures are visible only to someone reading logs |
| Synchronous provider calls, no queue/retry | Medium | Throughput and recovery cost are bounded by request latency and luck |
| Exact pgvector scan, no ANN index | Medium | Latency at realistic corpus size is unmeasured |
| Tag-pinned images, no image scanning/SBOM | Medium | Dependency audits now run in CI (2026-12-15), but image scanning, SBOM, and digest pinning remain unmanaged |
| Evaluator nomenclature policy is new and small | Low | Only 3 synthetic cases exercise the live path; the taxonomy is reviewed but narrow |

**Production readiness is not claimed.** Closing the High blockers above is the
minimum bar.

---

## 6. What was verified in this assessment

| Check | Command (from the stated directory) | Result |
| --- | --- | --- |
| Ruff | `python -m ruff check .` (backend) | `All checks passed!` |
| mypy | `python -m mypy app` (backend) | `Success: no issues found in 25 source files` |
| Offline tests | `python -m pytest -q` (backend) | **748 passed, 60 skipped** at assessment time (later 2026-12-15 quality pass: 742 passed, 66 skipped; see README) |
| Full tests with real PostgreSQL/pgvector + Redis | same command with integration env vars | **808 passed, 0 failed, 0 skipped** at assessment/quality-pass time |
| Frontend tests | `npm test` (frontend) | **28 passed, 0 failed** at assessment time (later 36, then 39 after follow-up UI tests; see README) |
| Frontend build | `npm run build` (frontend) | Success, 30 modules, ~3 s |
| Deterministic benchmark | `python -m scripts.evaluate_benchmark` | PASS (18 inventory cases; arithmetic only) |
| Fake benchmark | `python -m scripts.evaluate_benchmark --mode fake` | PASS (10/10 cases, 8/8 score agreement) |
| Retrieval evaluation | `python -m scripts.evaluate_retrieval` | 12 cases, deterministic fixture metrics unchanged |
| Chat evaluation | `python -m scripts.evaluate_chat` | 5/5 passed |
| Live UI demo | `node docs/evidence/live-demo/cdp-live-demo.mjs` | **12/12 checks passed**; see `docs/evidence/live-demo/README.md` |
| Live bounded benchmark, before prompt fix | `python -m scripts.evaluate_benchmark --mode bedrock --execute-live …` | 3/3 executed; 2/3 score matches; 2/3 strict checks (was 0/3 before the evaluator fix) |
| Live bounded benchmark, after prompt fix | same command, two runs | **3/3 strict and 3/3 score in both runs**; evidence in `docs/evidence/live-demo/live-benchmark-2026-12-14-after-remediation.json` and `…-repeat.json` |
| Live chat reliability verifier | `python -m scripts.verify_live_reliability --execute-live` | **4/4 first-try successes, 0 rejections, 0 repairs**; citation, grounding, multi-turn and abstention PASS; conflicting evidence OBSERVED |
| Live services | Docker PostgreSQL/pgvector 17 and Redis 7; Bedrock Nova Lite + Titan V2 in `ap-southeast-2` | Real calls succeeded; 13 live embeddings stored |

The live runs used synthetic fixtures only. Provider cost for the bounded
benchmark was 4,805 input / 650 output tokens, recorded at **US$0.000467**. The
browser session additionally used 13 document embeddings, one analysis, and a
small number of query embeddings/generations; no production-scale cost is implied.

---

## 7. Live benchmark: 0/3 → 2/3 → 3/3 strict

Historical result (2026-12-14, before this pass): application scores matched 3/3,
strict automated checks passed 0/3. Root cause was evaluator name handling: the
model labelled the requirement `AWS cloud experience` while the fixture expected
`AWS`, and exact normalized-name equality turned a naming difference into an
omission plus an unexpected requirement.

After the evaluator change (see §8), the bounded re-run produced:

| Metric | Result |
| --- | --- |
| Cases executed / provider invocations | 3 / 3 |
| Application score accuracy | 2/3 (100 and 50 matched; one 50 vs expected 100) |
| Exact label agreement | 0/3 |
| Taxonomy label agreement | 3/3 (all resolved `AWS cloud experience` → `AWS`) |
| Ambiguous aliases | 0 |
| Classification correct | 2/3 |
| Evidence resolved to the selected resume | 2/2 (100%) |
| Evidence source document matched the resume | 2/2 |
| Quote lexically mentions the requirement | 2/2 |
| Budget enforcement | `WITHIN_BUDGET` |
| Automated case checks | **2/3 passed** |

The remaining failing case at that point — `aws-services-professional`:

- **Expected:** `AWS` classified `full`, score 100.
- **Actual:** `AWS cloud experience` classified `partial`, score 50.
- **Failed assertion:** classification match (expected `full`, actual `partial`)
  and therefore score equality.
- **Model explanation captured:** “The resume mentions using AWS Lambda and S3, but
  does not explicitly state 'AWS cloud experience'.”
- **Root cause:** model-quality failure. The resume passage
  “Professional experience: Built services using AWS Lambda and S3.” directly
  demonstrates AWS experience; the model treated its own descriptive label as an
  exact-phrase requirement. It is not an evaluator defect and not a fixture
  mismatch.

After the targeted prompt rule (classify from direct evidence of the named
technology; “AWS cloud experience” is named `AWS`; Lambda/S3 fully demonstrate it),
two consecutive bounded runs produced:

| Metric | Run 1 | Run 2 |
| --- | --- | --- |
| Cases executed / invocations | 3 / 3 | 3 / 3 |
| Automated case checks | **3/3** | **3/3** |
| Score accuracy | **3/3** | **3/3** |
| Exact label agreement | 3/3 | 1/3 |
| Taxonomy label agreement | 0 (not needed) | 2/3 resolved |
| Evidence provenance / lexical support | 100% / 100% | 100% / 100% |
| Recorded cost | US$0.000473 | US$0.000467 |

Both runs classify `aws-services-professional` as `full`/100. Run 2 still emitted
the phrase label for two cases, so the reviewed taxonomy remains necessary. Both
runs end `REVIEW_REQUIRED` because independent human review is pending; three
synthetic cases are not a general accuracy claim. No threshold was relaxed and no
fixture was rewritten.

Historical benchmark evidence was not modified. New runs are stored separately at
`docs/evidence/live-demo/live-benchmark-2026-12-14.json` (2/3),
`…-after-remediation.json` and `…-repeat.json` (both 3/3).

---

## 8. Changes made in this pass (targeted, low risk)

1. **Evaluator taxonomy** (`backend/scripts/skill_taxonomy.py`, new): a small,
   reviewed alias table plus generic English qualifier stripping used only for
   evaluation. Unknown labels compare unchanged; aliases that resolve to more than
   one requirement on either side are ambiguous and never match.
2. **Separated evaluation tiers**
   (`backend/scripts/evaluate_benchmark.py`): exact-label and taxonomy-label
   agreement are reported separately; naming differences are listed, not hidden.
   Classification, score, uniqueness, citation membership, source-document
   provenance, and lexical evidence support still gate the case, so the change
   cannot turn a wrong assessment into a pass.
3. **Evidence checks**: added deterministic source-document and lexical-support
   checks alongside the existing quote-in-chunk check. These are explicitly
   labelled lexical proxies, not semantic entailment.
4. **Model instruction** (`backend/app/prompts.py`): one sentence asking for
   canonical technology names instead of job-description phrases. It reduced, but
   did not eliminate, the observed naming variation.
5. **Regression tests** (`backend/tests/test_evaluate_benchmark.py`): 7 new tests
   covering phrase-label resolution, wrong classifications, distinct technologies
   (Java vs JavaScript), ambiguous aliases, reviewed-aliases-only behavior,
   conservative lexical support, and provenance reporting. Total offline suite
   moved from 721 to 728 passing tests; the later reliability pass added 20 more
   (748 offline in total).

No application workflow, API contract, threshold, fixture, historical evidence, or
deployment asset was changed. No mock fallback was added.

A later live-reliability pass added one bounded repair attempt for rejected chat
outputs and analysis JSON-syntax failures, removed analysis chunk IDs from the chat
prompt, tolerated a single Markdown JSON fence, restated the exact repair schema,
and clarified the AWS classification instruction. Those changes are documented in
[LIVE_RELIABILITY_REMEDIATION.md](LIVE_RELIABILITY_REMEDIATION.md); no validation
gate or threshold was relaxed.

---

## 9. Reproducible verification commands

Run backend commands from `backend`, frontend commands from `frontend`, and the
CDP driver from the repository root. Replace `<user>`/`<password>` with your own
test credentials; never commit them.

```bash
# Lint and types
python -m ruff check .
python -m mypy app

# Offline suite
python -m pytest -q

# Full suite with real PostgreSQL/pgvector (5434) and Redis (6379/15)
POSTGRES_INTEGRATION_TEST_ENABLED=true \
POSTGRES_INTEGRATION_TEST_ALLOW_MIGRATIONS=true \
POSTGRES_INTEGRATION_TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@127.0.0.1:5434/skillbridge_test' \
REDIS_INTEGRATION_TEST_URL='redis://127.0.0.1:6379/15' \
python -m pytest -q

# Deterministic evaluations
python -m scripts.evaluate_benchmark
python -m scripts.evaluate_benchmark --mode fake
python -m scripts.evaluate_retrieval
python -m scripts.evaluate_chat

# Frontend
npm test
npm run build

# Bounded live benchmark (real AWS calls; synthetic data; ~US$0.0005 observed)
AWS_PROFILE=skillbridge-dev AWS_REGION=ap-southeast-2 LLM_PROVIDER=bedrock \
BEDROCK_MODEL_ID=amazon.nova-lite-v1:0 \
python -m scripts.evaluate_benchmark --mode bedrock --execute-live \
  --confirmation APPROVE_BEDROCK_PILOT \
  --cost-risk-acceptance ACCEPT_ESTIMATED_COST_RISK \
  --approved-model-id amazon.nova-lite-v1:0 \
  --approved-region ap-southeast-2 \
  --output ../docs/evidence/live-demo/live-benchmark-2026-12-14.json

# Live chat reliability verifier (real AWS calls; synthetic data; ceiling 34)
AWS_PROFILE=skillbridge-dev \
POSTGRES_INTEGRATION_TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@127.0.0.1:5435/skillbridge_rag_test' \
python -m scripts.verify_live_reliability --execute-live

# Live browser capture (requires the live backend on :8000 and Vite on :5173)
node docs/evidence/live-demo/cdp-live-demo.mjs

# Read-only AWS deployment readiness (creates nothing)
AWS_PROFILE=skillbridge-dev bash deploy/aws/preflight.sh
```

---

## 10. Assessment limitations

- No AWS provisioning, deployment, DNS, TLS, CloudFront, or instance-role Bedrock
  verification was performed; no paid infrastructure was created.
- No hosted OIDC/Cognito/Google login was run.
- No load, soak, concurrency, penetration, or compliance test was run.
- No backup/restore or migration rollback drill was run.
- Live quality evidence is three synthetic benchmark cases plus one small
  synthetic browser session; it is integration and behavior evidence, not general
  accuracy.
- Provider output is non-deterministic; results are tied to 2026-12-14, the model
  IDs above, and `ap-southeast-2`.
- The evaluation taxonomy covers the reviewed synthetic corpus and a few obvious
  aliases; it is not a general skill ontology.
