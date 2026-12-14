from __future__ import annotations

import asyncio
import logging

from fastapi.testclient import TestClient
import pytest

import app.main as api
from app.config import Settings, validate_production_settings
from app.security import (
    RequestSizeLimitMiddleware,
    SensitiveDataFilter,
    resolve_client_ip,
)


def production_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "production",
        "llm_provider": "bedrock",
        "document_store": "postgres",
        "database_url": "postgresql+psycopg://user:pass@db:5432/skillbridge",
        "redis_url": "redis://redis:6379/0",
        "development_identity_enabled": False,
        "oidc_issuer": "https://idp.example.test",
        "oidc_audience": "skillbridge-api",
        "oidc_jwks_uri": "https://idp.example.test/jwks",
        "cors_origins": "https://app.example.test",
        "rate_limit_upload_per_minute": 10,
        "rate_limit_analysis_per_minute": 10,
        "rate_limit_chat_per_minute": 20,
        "rate_limit_anonymous_per_minute": 30,
        "max_request_size_mb": 12,
    }
    values.update(overrides)
    return Settings.model_validate(values)


def test_complete_production_configuration_is_accepted() -> None:
    validate_production_settings(production_settings())


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"redis_url": None}, "REDIS_URL"),
        ({"database_url": None}, "DATABASE_URL"),
        ({"development_identity_enabled": True}, "DEVELOPMENT_IDENTITY_ENABLED"),
        ({"oidc_audience": None}, "OIDC_AUDIENCE"),
        ({"oidc_jwks_uri": "http://idp/jwks"}, "HTTPS"),
        ({"cors_origins": "*"}, "CORS_ORIGINS"),
        ({"cors_origins": "http://localhost:5173"}, "CORS_ORIGINS"),
        ({"rate_limit_chat_per_minute": 0, "rate_limit_per_minute": 0}, "CHAT"),
        ({"document_store": "memory"}, "DOCUMENT_STORE"),
        ({"llm_provider": "mock"}, "LLM_PROVIDER"),
        ({"oidc_algorithms": "HS256"}, "OIDC_ALGORITHMS"),
        ({"max_request_size_mb": 10}, "MAX_REQUEST_SIZE_MB"),
    ],
)
def test_incomplete_production_configuration_fails_startup(
    overrides: dict[str, object], message: str
) -> None:
    with pytest.raises(RuntimeError, match=message):
        validate_production_settings(production_settings(**overrides))


def test_development_configuration_is_not_forced_into_production_controls() -> None:
    validate_production_settings(Settings(_env_file=None, environment="development"))


def test_request_size_and_security_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api, "settings", Settings(_env_file=None, max_request_size_mb=1)
    )
    application = api.create_app()

    with TestClient(application) as client:
        too_large = client.post(
            "/api/documents/resume",
            headers={"X-Development-User": "owner"},
            content=b"x" * (1024 * 1024 + 1),
        )
        health = client.get("/api/health")

    assert too_large.status_code == 413
    assert health.headers["X-Content-Type-Options"] == "nosniff"
    assert health.headers["X-Frame-Options"] == "DENY"
    assert health.headers["Referrer-Policy"] == "no-referrer"


def test_invalid_content_length_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "settings", Settings(_env_file=None))
    application = api.create_app()

    with TestClient(application) as client:
        response = client.post(
            "/api/documents/resume",
            headers={"X-Development-User": "owner", "Content-Length": "nope"},
            content=b"data",
        )

    assert response.status_code == 400


def test_forwarded_addresses_are_only_trusted_from_configured_proxies() -> None:
    class Request:
        def __init__(self, peer: str, forwarded: str) -> None:
            class Client:
                host = peer

            self.client = Client()
            self.headers = {"x-forwarded-for": forwarded}

    direct = Request("203.0.113.5", "198.51.100.7")
    assert resolve_client_ip(direct, frozenset()) == "203.0.113.5"
    proxied = Request("10.0.0.2", "198.51.100.7, 10.0.0.2")
    assert resolve_client_ip(proxied, frozenset({"10.0.0.2"})) == "198.51.100.7"
    cidr = Request("172.18.0.5", "198.51.100.8, 172.18.0.5")
    assert resolve_client_ip(cidr, frozenset({"172.16.0.0/12"})) == "198.51.100.8"


def test_forwarded_port_is_removed_before_trust_checks() -> None:
    class Request:
        def __init__(self, peer: str, forwarded: str) -> None:
            class Client:
                host = peer

            self.client = Client()
            self.headers = {"x-forwarded-for": forwarded}

    # CloudFront's viewer-address header carries the ephemeral port.
    ipv4 = Request("172.18.0.5", "198.51.100.9:54321, 172.18.0.5")
    assert resolve_client_ip(ipv4, frozenset({"172.16.0.0/12"})) == "198.51.100.9"
    ipv6 = Request("172.18.0.5", "[2001:db8::7]:54321, 172.18.0.5")
    assert resolve_client_ip(ipv6, frozenset({"172.16.0.0/12"})) == "2001:db8::7"
    # A non-numeric suffix is not an address, so the trusted peer is used.
    invalid = Request("172.18.0.5", "198.51.100.9:forged, 172.18.0.5")
    assert resolve_client_ip(invalid, frozenset({"172.16.0.0/12"})) == "172.18.0.5"


def test_validation_errors_do_not_echo_request_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "settings", Settings(_env_file=None))
    application = api.create_app()

    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    marker = "PRIVATE-RESUME-TEXT-9f4c"
    with TestClient(loopback) as client:
        response = client.post(
            "/api/chat",
            headers={"X-Development-User": "owner"},
            json={
                "question": "Test",
                "resume_id": "resume",
                "job_id": "job",
                "analysis": {"requirements": [{"skill": marker}]},
            },
        )

    assert response.status_code == 422
    assert marker not in response.text
    assert all("input" not in error for error in response.json()["detail"])


def _run_size_limited_request(
    body_messages: list[dict], *, max_bytes: int
) -> tuple[list[dict], list[bytes]]:
    received: list[bytes] = []

    async def application(scope, receive, send) -> None:
        while True:
            message = await receive()
            received.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = RequestSizeLimitMiddleware(application, max_bytes=max_bytes)
    sent: list[dict] = []
    messages = list(body_messages)

    async def receive() -> dict:
        return messages.pop(0)

    async def send(message: dict) -> None:
        sent.append(message)

    asyncio.run(
        middleware(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            receive,
            send,
        )
    )
    return sent, received


def test_request_size_limit_rejects_chunked_bodies() -> None:
    sent, received = _run_size_limited_request(
        [
            {"type": "http.request", "body": b"abc", "more_body": True},
            {"type": "http.request", "body": b"def", "more_body": False},
        ],
        max_bytes=5,
    )

    assert sent[0]["status"] == 413
    assert received == []


def test_request_size_limit_allows_bounded_chunked_bodies() -> None:
    sent, received = _run_size_limited_request(
        [
            {"type": "http.request", "body": b"abc", "more_body": True},
            {"type": "http.request", "body": b"de", "more_body": False},
        ],
        max_bytes=5,
    )

    assert sent[0]["status"] == 200
    assert b"".join(received) == b"abcde"


def test_request_size_limit_rejects_oversized_content_length() -> None:
    async def application(scope, receive, send) -> None:  # pragma: no cover
        raise AssertionError("oversized request should not reach the application")

    middleware = RequestSizeLimitMiddleware(application, max_bytes=5)
    result: list[dict] = []

    async def receive() -> dict:  # pragma: no cover
        raise AssertionError("oversized request body should not be read")

    async def send(message: dict) -> None:
        result.append(message)

    asyncio.run(
        middleware(
            {
                "type": "http",
                "method": "POST",
                "path": "/",
                "headers": [(b"content-length", b"6")],
            },
            receive,
            send,
        )
    )
    assert result[0]["status"] == 413


def test_log_filter_redacts_tokens() -> None:
    record = logging.LogRecord(
        "test",
        logging.INFO,
        __file__,
        1,
        "authorization: Bearer %s and %s",
        ("abc.def.ghi", "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.signature"),
        None,
    )
    SensitiveDataFilter().filter(record)

    message = record.getMessage()
    assert "abc.def.ghi" not in message
    assert "eyJhbGci" not in message
    assert "[REDACTED]" in message
