---
name: add-endpoint
description: Use when adding or changing an API endpoint in the FastAPI backend. Applies the routes -> services -> repositories layering with tests.
---
For a new endpoint, work in this order and keep each piece small:

1. **Schema**: request and response Pydantic models.
2. **Service**: a method on a service class holding the logic; dependencies come through the constructor; raises domain exceptions.
3. **Repository / provider**: add a method to the existing interface (`Protocol`) and the in-memory implementation only if the service needs it.
4. **Route**: parse input, call the service, return the response. Under about 15 lines. Exceptions are mapped by handlers.
5. **Wiring**: register the dependency in the app factory.
6. **Tests**: a service test with fakes (happy path and main failure) and one API test through `TestClient`.
7. **Docs**: update the API section only if the contract changed.

Run ruff, mypy and pytest before finishing.
