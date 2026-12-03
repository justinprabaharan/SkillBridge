---
applyTo: "backend/**/*.py"
---
- Config via `pydantic-settings`, read once in the app factory. No `os.environ` calls elsewhere.
- Request and response shapes are Pydantic models in `models.py` (or `schemas/`). Domain errors are custom exceptions mapped to HTTP in exception handlers, not `HTTPException` inside services.
- Use plain `def` for routes that do blocking work (file parsing, SDK calls) or wrap it in `run_in_threadpool`. Never block the event loop in `async def`.
- Services take their repository and provider through the constructor. No imports of `main.py` globals.
- Logging: `logging` with structured `extra=` fields (request_id, latency_ms, tokens). No `print`.
- Format and lint with `ruff`, type-check with `mypy`. Fix warnings rather than silencing them.
