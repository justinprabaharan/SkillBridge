---
name: review-ai-generated-code
description: Review code that an AI assistant just wrote or changed, before it is committed. Use when asked to review, check or sanity-check generated code or a diff.
---
Review the diff as a skeptical senior engineer. Report findings, do not rewrite yet.

1. **Understanding**: Can each function be explained in one sentence? Flag anything that looks plausible but whose purpose is unclear.
2. **Scope**: Did it change more than the request needed? List unrequested files, dependencies, abstractions or config.
3. **Layering**: Business logic in routes? Module-level state? SDK calls outside providers?
4. **Special-casing**: Regexes, thresholds or branches that only make sense for one sample or test. Flag as high severity.
5. **Invented APIs**: Calls to functions, options or libraries that may not exist in the installed versions. Verify.
6. **Error handling and security**: swallowed exceptions, unvalidated input, secrets, logging of sensitive data, injection risks.
7. **Tests**: Do they check behaviour or mirror the code? Would they fail if the code were wrong?
8. **Simplest alternative**: What could be deleted or made simpler?

Output a table: severity, file:line, issue, suggested fix. End with a go / fix-first verdict.
