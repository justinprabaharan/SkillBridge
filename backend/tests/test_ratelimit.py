from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

import app.main as api
from app.config import Settings
from app.providers import MockProvider
from app.ratelimit import SlidingWindowRateLimiter


def test_limiter_allows_up_to_the_limit_then_reports_retry_after() -> None:
    limiter = SlidingWindowRateLimiter(limit=2, window_seconds=60)

    assert limiter.retry_after("owner") is None
    assert limiter.retry_after("owner") is None
    retry_after = limiter.retry_after("owner")

    assert retry_after is not None
    assert 0 < retry_after <= 60


def test_limiter_keys_owners_independently() -> None:
    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60)

    assert limiter.retry_after("owner-a") is None
    assert limiter.retry_after("owner-b") is None
    assert limiter.retry_after("owner-a") is not None


def test_limiter_window_expires_events(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1000.0}
    monkeypatch.setattr("app.ratelimit.monotonic", lambda: clock["now"])
    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=10)

    assert limiter.retry_after("owner") is None
    assert limiter.retry_after("owner") is not None
    clock["now"] += 11
    assert limiter.retry_after("owner") is None


def test_rate_limited_upload_returns_429_without_processing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api,
        "settings",
        Settings.model_validate(
            {"_env_file": None, "rate_limit_per_minute": 1}
        ),
    )
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    application = api.create_app()

    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    headers = {"X-Development-User": "limited-owner"}
    with TestClient(loopback) as client:
        first = client.post(
            "/api/documents/resume",
            headers=headers,
            files={"file": ("resume.txt", b"Python engineer")},
        )
        second = client.post(
            "/api/documents/resume",
            headers=headers,
            files={"file": ("resume.txt", b"Python engineer")},
        )

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["detail"] == "Too many requests; retry later."
    assert int(second.headers["Retry-After"]) >= 1
