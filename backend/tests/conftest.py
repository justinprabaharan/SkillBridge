import pytest
from fastapi.testclient import TestClient

import app.main as api


@pytest.fixture
def loopback_client() -> TestClient:
    async def direct_loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await api.app(scope, receive, send)

    return TestClient(direct_loopback)
