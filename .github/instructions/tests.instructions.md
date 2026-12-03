---
applyTo: "**/tests/**"
---
- Name tests `test_<behaviour>_<condition>`; one behaviour per test.
- Use hand-written fakes (in-memory repository, fake LLM provider) instead of patching internals.
- No network, no real credentials, no sleeps. A fixed fake LLM response per test.
- Prefer a few meaningful tests over many that mirror the code. If a test needs more than ~20 lines of setup, the code under test probably needs a simpler design.
