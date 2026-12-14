# AI usage log

This log records what the repository can support. It deliberately does **not** invent prompts, conversation dates, generated-code percentages, or development events that were not retained. Commit dates are repository evidence; they are not claimed as chat-session dates.

## Evidence-based entries

| Date (repository evidence) | Task | Tool / mode | Evidence in repository | Review and verification | What was changed or rejected | Lesson / rule |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-05 to 2026-12-11 | Iterative work on ingestion/chunking, evaluation fixtures, PostgreSQL persistence, pgvector retrieval, hybrid chat, and documentation | GitHub Copilot with tracked repository instructions and skills; commit history also contains `Agent host session … baseline checkpoint` entries | `.github/copilot-instructions.md`, `.github/instructions/`, `.github/skills/`, commits `a14b196` through `5f73c6d`, `docs/evaluation.md`, `docs/rag.md` | Offline tests, Ruff, frontend tests/build, deterministic evaluation scripts, and manual review of diffs and docs | Generated changes were treated as untrusted until tests and review passed. Special-case regexes or thresholds that only fit one sample were rejected in favour of general rules. | Keep AI-generated code small, testable, and behind interfaces; never let a generated threshold or vendor-specific case leak into production code. |
| 2026-12-10 | Bounded live Bedrock/Titan pilot on synthetic text | Scripted live run using the application provider boundary; no autonomous agent | `docs/evidence/rag-pilot-ledger.json`, `docs/evidence/vector-threshold-calibration.json`, `docs/evidence/calibration-run.log` | Fixed request ceiling, one SDK attempt per request, approval confirmations, ledger counts, observed token usage, and explicit pass/fail checks | The run verified integration and grounding on synthetic inputs. It was not used to claim model accuracy. The vector-only threshold was calibrated rather than guessed. | Separate live integration evidence from offline contract evidence. Record cost, request counts, and failures instead of summarizing a run as "it works". |
| 2026-12-14 | Documentation cleanup, CI addition, mypy baseline repair, obsolete-field/artifact removal | OpenCode coding agent under developer direction | Working-tree changes from this pass; commands and results in the final implementation report | Re-ran backend tests, Ruff, mypy, frontend tests, frontend build, and offline evaluation scripts. Checked README links and claims against code and evidence. | Rejected broad `# type: ignore` comments, global strictness changes, mocked behavior changes, and fabricated AI-mode screenshots. Fixed type errors at their source and used a narrow mypy override only for third-party packages without type information. Removed the unused Anthropic settings and the tracked review patch after confirming no supported references. | Prefer root-cause fixes over suppression. Do not let documentation claim a state the code and evidence cannot reproduce. |

## How generated work was reviewed

1. **Scope first.** Did the change touch only what the task required? Unrequested dependencies, abstractions, and configuration were removed.
2. **Behavior, not compilation.** Tests had to fail if the behavior were wrong; tests that merely restated the implementation were not accepted as evidence.
3. **Invented APIs and versions.** Calls were checked against the installed versions in `backend/requirements.txt` and `frontend/package-lock.json`.
4. **Security and failure paths.** Upload validation, owner isolation, provider errors, stale analyses, invalid model output, and secret logging were reviewed explicitly.
5. **Evidence labels.** Claims were labelled as verified locally, verified in a historical live run, implemented but unverified, mocked, planned, or not implemented.
6. **Independent commands.** Verification used the repository's real commands (`pytest`, `ruff`, `mypy`, `npm test`, `npm run build`) rather than an AI summary of them.

## Items the developer must confirm

These cannot be established from the repository and must not be guessed:

- [ ] The exact AI coding tools used across the project (for example Copilot, an agent host, or another assistant) and which tasks each assisted with.
- [ ] Whether the `Agent host session …` commit metadata refers to a specific tool that should be named in the submission.
- [ ] Any representative prompt or interaction the developer wants to quote. No prompt text is retained in the repository.
- [ ] The developer's own statement on architecture decisions, security review, and final verification responsibility.
- [ ] Any required assignment-specific wording about AI usage that is not covered by this log.

## Rules adopted from this project

The tracked Copilot instructions and skills already encode the working rules used here:

- Treat model output and uploaded documents as untrusted.
- Validate against schemas; verify quotes and citations against source text.
- Compute numbers in code, not in the model.
- Log request ID, model, latency, and token counts, never prompt contents or personal data.
- Keep prompts in one versioned module.
- Give every LLM feature a small evaluation set and a runnable script.
- Run tests and the linter before declaring work complete.
- Do not write personal reflections for the developer; mark them for confirmation instead.
