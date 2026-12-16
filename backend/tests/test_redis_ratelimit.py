from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from collections.abc import Iterator
import os
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from redis import Redis
from redis.exceptions import RedisError

import app.main as api
from app.config import Settings
from app.providers import MockProvider
from app.ratelimit import RateLimiterUnavailable, RedisRateLimiter

REDIS_URL = os.environ.get("REDIS_INTEGRATION_TEST_URL", "redis://127.0.0.1:6379/15")


@pytest.fixture(scope="module")
def redis_client() -> Iterator[Redis]:
    client = Redis.from_url(
        REDIS_URL, socket_connect_timeout=1, socket_timeout=1, decode_responses=False
    )
    try:
        client.ping()
    except RedisError:
        if os.environ.get("REDIS_INTEGRATION_TEST_REQUIRED", "").lower() == "true":
            pytest.fail(
                "Redis integration tests are required but Redis is unreachable.",
                pytrace=False,
            )
        pytest.skip("Redis integration tests were not requested.")
    try:
        yield client
    finally:
        try:
            client.flushdb()
        finally:
            client.close()


@pytest.fixture
def limiter(redis_client: Redis) -> RedisRateLimiter:
    redis_client.flushdb()
    return RedisRateLimiter(redis_client, window_seconds=60)


def test_atomic_limit_is_enforced(limiter: RedisRateLimiter) -> None:
    key = f"test:{uuid4()}"
    outcomes = [limiter.retry_after(key, 3) for _ in range(6)]

    assert outcomes[:3] == [None, None, None]
    assert all(value is not None and value > 0 for value in outcomes[3:])


def test_keys_and_categories_are_independent(limiter: RedisRateLimiter) -> None:
    assert limiter.retry_after("chat:user:a", 1) is None
    assert limiter.retry_after("analysis:user:a", 1) is None
    assert limiter.retry_after("chat:user:b", 1) is None
    assert limiter.retry_after("chat:user:a", 1) is not None


def test_multiple_clients_share_the_window(redis_client: Redis) -> None:
    first = RedisRateLimiter(redis_client, window_seconds=60)
    second = RedisRateLimiter(redis_client, window_seconds=60)
    key = f"shared:{uuid4()}"

    assert first.retry_after(key, 2) is None
    assert second.retry_after(key, 2) is None
    assert first.retry_after(key, 2) is not None


def test_concurrent_requests_cannot_exceed_the_limit(limiter: RedisRateLimiter) -> None:
    key = f"concurrent:{uuid4()}"

    with ThreadPoolExecutor(max_workers=16) as pool:
        outcomes = list(pool.map(lambda _: limiter.retry_after(key, 5), range(40)))

    assert sum(value is None for value in outcomes) == 5


def loopback_client(application) -> TestClient:
    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    return TestClient(loopback)


def test_api_returns_429_with_retry_after_from_shared_store(
    monkeypatch: pytest.MonkeyPatch, redis_client: Redis
) -> None:
    redis_client.flushdb()
    monkeypatch.setattr(
        api,
        "settings",
        Settings(
            _env_file=None,
            rate_limit_per_minute=1,
            redis_url=REDIS_URL,
            redis_timeout_seconds=2,
        ),
    )
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    application = api.create_app()
    owner = f"redis-owner-{uuid4()}"

    with loopback_client(application) as client:
        first = client.post(
            "/api/documents/resume",
            headers={"X-Development-User": owner},
            files={"file": ("resume.txt", b"Python engineer")},
        )
        second = client.post(
            "/api/documents/resume",
            headers={"X-Development-User": owner},
            files={"file": ("resume.txt", b"Python engineer")},
        )

    assert first.status_code == 200
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) >= 1
    assert second.json()["detail"] == "Too many requests; retry later."


def test_unauthenticated_requests_are_limited_per_ip(
    monkeypatch: pytest.MonkeyPatch, redis_client: Redis
) -> None:
    from fastapi import Depends, FastAPI

    redis_client.flushdb()
    monkeypatch.setattr(
        api,
        "settings",
        Settings(
            _env_file=None,
            rate_limit_anonymous_per_minute=2,
            redis_url=REDIS_URL,
        ),
    )
    application = FastAPI()
    application.state.rate_limiter = RedisRateLimiter(redis_client, window_seconds=60)

    @application.get(
        "/probe", dependencies=[Depends(api.rate_limit("chat"))]
    )
    def probe() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(application) as client:
        statuses = [client.get("/probe").status_code for _ in range(3)]

    assert statuses == [200, 200, 429]


def test_redis_outage_fails_closed() -> None:
    broken_client = Redis.from_url(
        "redis://127.0.0.1:6399/0",
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
    )
    limiter = RedisRateLimiter(broken_client, window_seconds=60)

    with pytest.raises(RateLimiterUnavailable):
        limiter.retry_after(f"outage:{uuid4()}", 1)
    limiter.close()


def test_api_returns_503_when_shared_limiter_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api,
        "settings",
        Settings(
            _env_file=None,
            rate_limit_per_minute=1,
            redis_url="redis://127.0.0.1:6399/0",
            redis_timeout_seconds=0.2,
        ),
    )
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    application = api.create_app()

    with loopback_client(application) as client:
        response = client.post(
            "/api/documents/resume",
            headers={"X-Development-User": "outage-owner"},
            files={"file": ("resume.txt", b"Python engineer")},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Rate limiting is unavailable. Retry later."
