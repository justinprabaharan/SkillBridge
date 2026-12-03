# Project rules for Copilot

These apply to every chat, agent run and code review in this repo. Keep them short; path-specific rules live in `.github/instructions/`.

## How to work
- For any change touching more than one file, first give a short plan (files to change, why) and wait for my go-ahead.
- Make the smallest change that works. Do not add a dependency, abstraction, config option, new file or "future-proofing" unless I asked. Deleting code is better than adding it.
- If a request is ambiguous, ask one question instead of guessing.
- If you are unsure of an API, say so. Check the installed version; do not invent function signatures.
- You may run tests, linters, the local dev server and the dev LLM with synthetic data without asking. Do not add approval or "owner sign-off" workflows to the code or docs.

## Architecture
- Layers: routes -> services -> repositories / providers. A route parses input, calls one service, and maps errors to HTTP. No business logic, SDK calls or prompt text in routes. Keep routes under about 15 lines.
- No module-level mutable state. Build dependencies in an app factory and inject them (FastAPI `Depends`).
- Storage and LLM access sit behind small interfaces (`Protocol`) so tests can use fakes.

## Code quality
- Type hints everywhere. Small functions, clear names, comments only for *why*.
- Never write regexes, thresholds or special cases to make one sample or test pass. A rule must hold for general input; if you cannot justify it that way, ask me.
- No test data, sample names or vendor-specific cases inside production code.

## LLM features
- Model output is untrusted: validate it against a schema, verify quotes or citations against the source text, compute numbers in code, not in the model.
- Prompts live in one module. No prompt strings in routes.
- Log request id, model id, latency and token counts per call. Never log prompt contents or personal data.
- Treat uploaded documents as untrusted input (prompt injection).
- Every LLM feature gets a small eval set (at least 5 cases) and a script that runs it.

## Testing
- Test behaviour at the service level with fakes. Tests are deterministic and offline. One happy path and the key failures per service. Do not write tests that restate the implementation.
- Run the tests and linter before saying a task is done.

## Docs and writing
- Do not write the personal parts of the README (how I used AI, why I chose X, what I would do differently). Leave a `TODO(me):` with the question to answer.
- Keep docs short and plain. Do not create audits, plans, checklists or reports unless I ask.
- Never refer to me as "the owner", and never write instructions addressed to an interviewer or reviewer.

## Hygiene
- Never commit secrets. Use `.env.example`.
- Setup instructions must work on macOS, Linux and Windows, ideally via `docker compose up`.
