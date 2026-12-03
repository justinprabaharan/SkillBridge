---
name: llm-feature-checklist
description: Use when designing, building or reviewing any feature that calls an LLM (RAG, extraction, classification, agents). Ensures schema validation, grounding, evals, observability and guardrails.
---
Before calling an LLM feature done, confirm each item and say where it lives in the code:

- **Interface**: one provider interface; the SDK is imported in one module only.
- **Output contract**: a Pydantic schema; invalid output is rejected with a clear error, never repaired silently.
- **Grounding**: quotes or citations are verified against the source text in code.
- **Determinism where possible**: scores, totals and rankings are computed in code from model labels.
- **Prompting**: prompts in one versioned module; untrusted text is delimited and labelled as data.
- **Guardrails**: input size limits, prompt-injection note in the system prompt, no tool or data access beyond the task.
- **Observability**: per call request id, model id, latency, input/output tokens, outcome. No prompt text in logs.
- **Evaluation**: 5+ synthetic cases with a runner and a results table in the README (what it gets right and wrong).
- **Cost and limits**: timeout, max output tokens, and a note on cost per request.
- **Failure modes**: what the user sees on timeout, throttle, or malformed output.
