# AI usage log

This log records what repository evidence and the developer's retained working record support. It does not invent prompts, conversation dates, usage percentages, model versions, or per-line/per-commit tool attribution. Commit dates and trailers are repository evidence, not proof of a specific assistant session.

## Assistant usage entries

| Period / date | Work | Coding assistant / mode | Repository or run evidence | Review, verification, and rejected output |
| --- | --- | --- | --- | --- |
| 2026-12-05 to 2026-12-11 | Ingestion/chunking, evaluation fixtures, PostgreSQL persistence, pgvector retrieval, hybrid retrieval, grounded chat, and related documentation | GitHub Copilot with tracked repository instructions and skills. Commit metadata includes `Agent host session` trailers; the exact host/tool for each session is not verifiable from the repository and is not attributed to a specific assistant. | `.github/copilot-instructions.md`, `.github/instructions/`, `.github/skills/`, commit history, `docs/evaluation.md`, `docs/rag.md` | Developer reviewed diffs and ran offline tests, Ruff, frontend tests/build, and deterministic evaluation scripts. Suggestions were treated as untrusted until tests/review passed; sample-specific regexes and thresholds were rejected in favour of general rules with tests. |
| 2026-12-14 | Documentation cleanup, CI addition, mypy baseline repair, obsolete-field/artifact removal | OpenCode coding agent under developer direction | Working-tree changes recorded in the repository history; verification commands recorded in the project report | Developer directed scope and accepted/rejected suggestions. Checks re-run included backend tests, Ruff, mypy, frontend tests/build, and offline evaluation scripts. Rejected broad `# type: ignore` suppressions, global strictness changes, mocked-behavior changes, and fabricated screenshots. Fixed type errors at source and used a narrow mypy override only for untyped third-party packages; removed unused Anthropic settings and a tracked review patch after confirming no supported references. |
| 2026-12-15 (working-tree changes, later committed) | Assignment remediation: remove demo-specific classification rules and add adversarial generalization tests; de-bias analysis prompt to `skillbridge-analysis-v2`; implement explicit cross-job chat backend/UI and focused tests; add 15-case versioned offline evaluation dataset/script; rewrite README concisely; reconcile this AI usage log | OpenCode coding agent under developer direction | Changes in `backend/app/analysis.py`, `backend/app/main.py`, `backend/app/prompts.py`, `backend/app/chat_flow.py`, `backend/app/job_references.py`, frontend `jobs.ts`/`main.tsx`, tests, fixtures, `README.md`, and `docs/ai-usage-log.md` (later recorded in repository history); verification results in the final report | Developer set requirements and remains responsible for accepting changes and final verification. Suggestions that weakened auth/isolation/rate limits, introduced agents/MCP/LangChain/LangGraph, added unnecessary dependencies, or invented live/model-quality claims were rejected. No commit, push, history rewrite, or live Bedrock/Titan call was performed in this pass. |
| 2026-12-16 (working-tree changes, later committed) | Adversarial-review remediation: shared backend/frontend job-reference parser and parity corpus; version-vs-duration version parsing; cloud-provider alias/alternative/migration handling; negation and applied-evidence clause fixes; compound-technology AND/OR refinement; stronger offline-evaluation failure paths and separated cross-job metrics; deterministic catalog ordering and chat-label deletion handling; regression tests and documentation corrections | OpenCode coding agent under developer direction | Changes in backend analysis, catalog, chat flow, job references, offline evaluator, tests/fixtures, frontend `jobs.ts`/`main.tsx` and tests, `README.md`, and `docs/evaluation.md` (later recorded in repository history); verification results in the final report | Developer set findings and constraints; fixes stayed within them. Rejected weakening auth/isolation/stale-analysis/citation checks, mocks replacing real behavior, architecture changes, paid dependencies, and live provider calls. Added failing-behavior regression tests, ran full offline backend pytest/Ruff/mypy, frontend tests/lint/typecheck/build, the offline fixture evaluator, and `git diff --check`. No commit, push, or history rewrite was performed. |

README Engineering Reflections, written by the candidate, also confirms ChatGPT and Claude Code for technical reasoning and architectural discussions, and GitHub Copilot for coding assistance. Those reflections do not give dates, prompts, or session details, so this log does not assign those uses to a specific dated period.

## What is verifiable versus not claimed

- **Suggestions:** generated code, tests, docs, and analysis were proposals; the developer decided what entered the working tree and is accountable for the submission.
- **Developer decisions:** scope, architecture boundaries, security constraints, prompt versioning, evaluation design, and final claims were developer-directed. The developer explicitly required no auth/tenant/rate-limit weakening, no security claims without evidence, and no live calls in this remediation.
- **Executed checks:** verification used repository commands (`pytest`, `ruff`, `mypy`, evaluation scripts, `npm test`, `npm run lint`, `npm run typecheck`, `npm run build`) and the actual outputs are reported in the final report. Offline fixtures test application behavior; they do not measure live model accuracy.
- **Unverifiable / not claimed:** exact assistant model versions, token usage percentages, retained prompt text, session dates beyond repository evidence, which specific assistant wrote individual lines or commits, and commit attribution to a named assistant. No prompt text or per-session logs are retained in the repository, so none is reconstructed here.
- **Product runtime is separate:** Amazon Nova Lite and Titan Text Embeddings V2 usage by the application is runtime provider behavior documented in `docs/evaluation.md` with dated synthetic live-pilot evidence, not coding-assistant usage.

## How generated work was reviewed

1. **Scope first:** changes stayed within assigned findings; unrequested dependencies, abstractions, services, or frameworks were rejected.
2. **Behavior over compilation:** tests had to fail if behavior changed; tests restating implementation details were not accepted as evidence.
3. **API/version checks:** calls were checked against installed versions in `backend/requirements.txt` and `frontend/package-lock.json`.
4. **Security and failure paths:** upload validation, owner isolation, provider failures, stale analyses, invalid/ungrounded model output, and secret logging were reviewed explicitly.
5. **Evidence labels:** claims are labelled implemented and locally verified, historical live run on synthetic data, mock, planned/unimplemented, or not measured.
6. **Independent commands:** verification used repository commands and their real outputs rather than an assistant summary.

## Rules adopted from this project

- Treat model output and uploaded documents as untrusted; validate schemas and verify quotes/citations against source text.
- Compute numbers in code, not in the model; keep required/preferred weighting and rounding deterministic.
- Keep prompts in one versioned module and label prompt/model versions in evaluation reports.
- Version a small synthetic evaluation set and run it offline; separate contract checks from live model-quality claims.
- Keep auth, owner isolation, rate limiting, and production fail-closed behavior intact; do not add hidden fallbacks or weaken limits for demos.
- Run tests, linters, type checks, and builds before declaring work complete; never invent prompt/session details for the developer.
