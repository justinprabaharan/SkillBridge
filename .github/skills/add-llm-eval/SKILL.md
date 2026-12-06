---
name: add-llm-eval
description: Add a small evaluation set and runner for an LLM feature
disable-model-invocation: true
---
For ${input:feature:the LLM feature}, add:
1. `evals/cases.json` with at least 5 realistic synthetic cases (input, expected properties). Mix easy cases and at least one adversarial one (prompt injection or missing evidence).
2. `evals/run.py` that runs the real provider (or `--fake` for CI), checks each case, and prints a results table (case, pass/fail, latency, tokens).
Keep it under about 100 lines. Do not add heuristics to production code to make cases pass; report failures instead.
