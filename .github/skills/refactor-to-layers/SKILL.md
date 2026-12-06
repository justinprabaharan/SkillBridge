---
name: refactor-to-layers
description: Move logic out of a route handler into services and repositories
disable-model-invocation: true
---
Refactor ${input:target:the route or module to refactor} into the project's layers.

Steps, one at a time, running tests after each:
1. List every responsibility the code currently has (validation, state, retrieval, prompt building, model call, output checks, error mapping).
2. Propose the service and repository interfaces (`Protocol`) and where each responsibility goes. Show me this before editing.
3. After I approve: extract the repository, then the service, then slim the route to parse -> service -> map errors.
4. Remove module-level mutable state; inject via `Depends` from the app factory.
5. Add service-level tests with fakes. Do not change behaviour.
