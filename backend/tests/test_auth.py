from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import httpx
import jwt
import pytest

from app.auth import (
    AuthenticationError,
    JWKSCache,
    OIDCVerifier,
)
from app.config import Settings
import app.identity as identity

ISSUER = "https://idp.example.test"
AUDIENCE = "skillbridge-api"
JWKS_URI = "https://idp.example.test/jwks"
KID = "test-key-1"
COGNITO_ISSUER = (
    "https://cognito-idp.ap-southeast-2.amazonaws.com/ap-southeast-2_jlPxH5RSq"
)
COGNITO_CLIENT_ID = "3b1b3oits55uhsri8d5eeonvc"
COGNITO_JWKS_URI = f"{COGNITO_ISSUER}/.well-known/jwks.json"


def rsa_pair() -> tuple[rsa.RSAPrivateKey, dict]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update({"kid": KID, "use": "sig", "alg": "RS256"})
    return private_key, jwk


@pytest.fixture(scope="module")
def key_material() -> tuple[rsa.RSAPrivateKey, dict]:
    return rsa_pair()


def settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="production",
        development_identity_enabled=False,
        llm_provider="bedrock",
        document_store="postgres",
        database_url="postgresql+psycopg://user:pass@db:5432/skillbridge",
        redis_url="redis://redis:6379/0",
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_jwks_uri=JWKS_URI,
        oidc_algorithms="RS256,ES256",
        cors_origins="https://app.example.test",
        rate_limit_per_minute=30,
        max_request_size_mb=12,
    )


def cognito_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "test",
        "development_identity_enabled": False,
        "llm_provider": "mock",
        "document_store": "memory",
        "oidc_provider": "cognito",
        "oidc_issuer": COGNITO_ISSUER,
        "oidc_client_id": COGNITO_CLIENT_ID,
        "oidc_jwks_uri": COGNITO_JWKS_URI,
        "oidc_algorithms": "RS256,ES256",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def verifier(
    keys: list[dict],
    *,
    handler_counter: list[int] | None = None,
    configured: Settings | None = None,
    jwks_uri: str = JWKS_URI,
) -> OIDCVerifier:
    def handler(request: httpx.Request) -> httpx.Response:
        if handler_counter is not None:
            handler_counter.append(1)
        return httpx.Response(200, json={"keys": keys})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cache = JWKSCache(jwks_uri, algorithms=["RS256", "ES256"], client=client)
    return OIDCVerifier(configured or settings(), jwks=cache)


def token(
    private_key: rsa.RSAPrivateKey,
    *,
    sub: str = "user-1",
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
    expires_in: int = 300,
    not_before: int = -5,
    kid: str | None = KID,
) -> str:
    now = datetime.now(timezone.utc)
    headers = {"kid": kid} if kid is not None else {}
    return jwt.encode(
        {
            "sub": sub,
            "iss": issuer,
            "aud": audience,
            "iat": int(now.timestamp()),
            "nbf": int((now + timedelta(seconds=not_before)).timestamp()),
            "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
        },
        private_key,
        algorithm="RS256",
        headers=headers,
    )


def cognito_token(
    private_key: rsa.RSAPrivateKey,
    *,
    sub: str = "user-1",
    issuer: str = COGNITO_ISSUER,
    client_id: str = COGNITO_CLIENT_ID,
    token_use: str = "access",
    expires_in: int = 300,
    not_before: int = -5,
    kid: str | None = KID,
    omit: tuple[str, ...] = (),
    extra: dict | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    headers = {"kid": kid} if kid is not None else {}
    payload: dict = {
        "sub": sub,
        "iss": issuer,
        "iat": int(now.timestamp()),
        "nbf": int((now + timedelta(seconds=not_before)).timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
        "token_use": token_use,
        "client_id": client_id,
    }
    if extra:
        payload.update(extra)
    for name in omit:
        payload.pop(name, None)
    return jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
        headers=headers,
    )


def test_valid_token_uses_verified_subject(key_material) -> None:
    private_key, jwk = key_material
    result = verifier([jwk]).verify(token(private_key))

    assert result.subject == "user-1"
    assert result.issuer == ISSUER


def test_expired_token_is_rejected(key_material) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        verifier([jwk]).verify(token(private_key, expires_in=-120))


def test_not_yet_valid_token_is_rejected(key_material) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        verifier([jwk]).verify(token(private_key, not_before=600))


@pytest.mark.parametrize(
    "overrides",
    [
        {"issuer": "https://attacker.example.test"},
        {"audience": "another-api"},
    ],
)
def test_wrong_issuer_or_audience_is_rejected(key_material, overrides: dict) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        verifier([jwk]).verify(token(private_key, **overrides))


def test_token_signed_by_untrusted_key_is_rejected(key_material) -> None:
    _, jwk = key_material
    attacker_key, _ = rsa_pair()
    with pytest.raises(AuthenticationError):
        verifier([jwk]).verify(token(attacker_key))


def test_unsigned_and_symmetric_algorithms_are_rejected(key_material) -> None:
    _, jwk = key_material
    unsigned = jwt.encode(
        {"sub": "user-1", "iss": ISSUER, "aud": AUDIENCE, "exp": 9999999999},
        key=None,
        algorithm="none",
    )
    with pytest.raises(AuthenticationError):
        verifier([jwk]).verify(unsigned)


def test_missing_or_malformed_token_is_rejected(key_material) -> None:
    _, jwk = key_material
    active = verifier([jwk])
    for candidate in ("", "not-a-jwt", "a.b.c"):
        with pytest.raises(AuthenticationError):
            active.verify(candidate)


def cognito_verifier(keys: list[dict], **overrides: object) -> OIDCVerifier:
    return verifier(
        keys,
        configured=cognito_settings(**overrides),
        jwks_uri=COGNITO_JWKS_URI,
    )


def test_valid_cognito_access_token_uses_verified_subject(key_material) -> None:
    private_key, jwk = key_material
    result = cognito_verifier([jwk]).verify(cognito_token(private_key))

    assert result.subject == "user-1"
    assert result.issuer == COGNITO_ISSUER
    assert result.claims["token_use"] == "access"
    assert result.claims["client_id"] == COGNITO_CLIENT_ID


def test_cognito_token_signed_by_untrusted_key_is_rejected(key_material) -> None:
    _, jwk = key_material
    attacker_key, _ = rsa_pair()
    with pytest.raises(AuthenticationError):
        cognito_verifier([jwk]).verify(cognito_token(attacker_key))


@pytest.mark.parametrize(
    "overrides",
    [
        {"issuer": "https://cognito-idp.ap-southeast-2.amazonaws.com/other-pool"},
        {"client_id": "another-app-client"},
    ],
)
def test_cognito_wrong_issuer_or_client_id_is_rejected(
    key_material, overrides: dict
) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        cognito_verifier([jwk]).verify(cognito_token(private_key, **overrides))


def test_cognito_token_without_client_id_is_rejected(key_material) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        cognito_verifier([jwk]).verify(cognito_token(private_key, omit=("client_id",)))


def test_cognito_id_token_is_not_accepted_as_a_bearer_token(key_material) -> None:
    private_key, jwk = key_material
    id_token = cognito_token(
        private_key,
        token_use="id",
        extra={"aud": COGNITO_CLIENT_ID, "auth_time": 1},
    )
    with pytest.raises(AuthenticationError):
        cognito_verifier([jwk]).verify(id_token)


def test_cognito_expired_token_is_rejected(key_material) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        cognito_verifier([jwk]).verify(cognito_token(private_key, expires_in=-120))


@pytest.mark.parametrize("claim", ["sub", "iss", "exp", "iat", "token_use", "client_id"])
def test_cognito_missing_required_claim_is_rejected(key_material, claim: str) -> None:
    private_key, jwk = key_material
    with pytest.raises(AuthenticationError):
        cognito_verifier([jwk]).verify(cognito_token(private_key, omit=(claim,)))


def test_cognito_issuer_is_detected_automatically() -> None:
    configured = cognito_settings(oidc_provider="auto")
    assert configured.oidc_provider_mode == "cognito"
    assert configured.oidc_configured is True


def test_cognito_does_not_reuse_audience_as_client_id() -> None:
    configured = cognito_settings(
        oidc_client_id=None,
        oidc_audience=COGNITO_CLIENT_ID,
    )
    assert configured.oidc_provider_mode == "cognito"
    assert configured.oidc_configured is False


def test_generic_issuer_stays_generic() -> None:
    assert settings().oidc_provider_mode == "generic"


def test_unknown_key_id_triggers_one_rotation_refresh(key_material) -> None:
    private_key, jwk = key_material
    rotated_key, rotated_jwk = rsa_pair()
    rotated_jwk["kid"] = "test-key-2"
    calls: list[int] = []
    state = {"keys": [jwk]}
    holder: dict[str, OIDCVerifier] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json={"keys": state["keys"]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    holder["verifier"] = OIDCVerifier(
        settings(),
        jwks=JWKSCache(JWKS_URI, algorithms=["RS256"], client=client),
    )
    # Prime the cache with the original key set before rotating.
    assert holder["verifier"].verify(token(private_key)).subject == "user-1"
    state["keys"] = [jwk, rotated_jwk]

    result = holder["verifier"].verify(
        token(rotated_key, kid="test-key-2")
    )

    assert result.subject == "user-1"
    assert len(calls) == 2  # initial fetch plus one rotation refresh


def test_jwks_outage_fails_closed(key_material) -> None:
    private_key, _ = key_material

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    unavailable = OIDCVerifier(
        settings(), jwks=JWKSCache(JWKS_URI, algorithms=["RS256"], client=client)
    )

    with pytest.raises(Exception) as exc:
        unavailable.verify(token(private_key))

    assert type(exc.value).__name__ == "AuthenticationUnavailable"


def identity_app(active: OIDCVerifier, configured: Settings) -> FastAPI:
    application = FastAPI()
    application.state.oidc_verifier = active

    @application.get("/whoami")
    def whoami(owner: str = Depends(identity.get_current_owner_id)) -> dict[str, str]:
        return {"owner": owner}

    identity.get_settings = lambda: configured  # type: ignore[assignment]
    return application


@pytest.fixture
def restore_identity_settings() -> Iterator[None]:
    original = identity.get_settings
    try:
        yield
    finally:
        identity.get_settings = original  # type: ignore[assignment]


def test_api_requires_a_bearer_token_when_development_identity_is_off(
    key_material, restore_identity_settings
) -> None:
    private_key, jwk = key_material
    application = identity_app(verifier([jwk]), settings())

    with TestClient(application) as client:
        assert client.get("/whoami").status_code == 401
        assert (
            client.get("/whoami", headers={"X-Development-User": "spoofed"}).status_code
            == 401
        )
        valid = client.get(
            "/whoami", headers={"Authorization": f"Bearer {token(private_key)}"}
        )

    assert valid.status_code == 200
    assert valid.json() == {"owner": "user-1"}


def test_api_rejects_invalid_tokens_without_falling_back_to_headers(
    key_material, restore_identity_settings
) -> None:
    _, jwk = key_material
    attacker_key, _ = rsa_pair()
    application = identity_app(verifier([jwk]), settings())

    with TestClient(application) as client:
        response = client.get(
            "/whoami",
            headers={
                "Authorization": f"Bearer {token(attacker_key)}",
                "X-Development-User": "spoofed",
            },
        )

    assert response.status_code == 401


def test_api_accepts_cognito_access_token_and_rejects_id_token(
    key_material, restore_identity_settings
) -> None:
    private_key, jwk = key_material
    configured = cognito_settings(environment="production")
    application = identity_app(cognito_verifier([jwk]), configured)

    with TestClient(application) as client:
        valid = client.get(
            "/whoami",
            headers={"Authorization": f"Bearer {cognito_token(private_key)}"},
        )
        id_token = client.get(
            "/whoami",
            headers={
                "Authorization": (
                    "Bearer "
                    + cognito_token(
                        private_key,
                        token_use="id",
                        extra={"aud": COGNITO_CLIENT_ID},
                    )
                )
            },
        )

    assert valid.status_code == 200
    assert valid.json() == {"owner": "user-1"}
    assert id_token.status_code == 401


def test_development_identity_is_limited_to_development_and_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    development = Settings(_env_file=None, environment="development")
    monkeypatch.setattr(identity, "get_settings", lambda: development)
    application = FastAPI()

    @application.get("/whoami")
    def whoami(owner: str = Depends(identity.get_current_owner_id)) -> dict[str, str]:
        return {"owner": owner}

    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    assert TestClient(loopback).get("/whoami").json() == {"owner": "development-user"}
    assert TestClient(application).get("/whoami").status_code == 403


def test_end_to_end_authenticated_workflow_enforces_ownership(
    key_material, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.providers import MockProvider
    import app.main as api

    private_key, jwk = key_material
    configured = Settings(
        _env_file=None,
        environment="test",
        development_identity_enabled=False,
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_jwks_uri=JWKS_URI,
        llm_provider="mock",
        document_store="memory",
    )
    active = verifier([jwk])
    monkeypatch.setattr(api, "settings", configured)
    monkeypatch.setitem(api.app.state._state, "provider", MockProvider())
    monkeypatch.setattr(api, "build_oidc_verifier", lambda _settings: active)
    monkeypatch.setattr(identity, "get_settings", lambda: configured)
    application = api.create_app()

    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)

    alice = {"Authorization": f"Bearer {token(private_key, sub='alice')}"}
    bob = {"Authorization": f"Bearer {token(private_key, sub='bob')}"}

    with TestClient(loopback) as client:
        resume = client.post(
            "/api/documents/resume",
            headers=alice,
            files={"file": ("resume.txt", b"Python engineer")},
        )
        job = client.post(
            "/api/documents/jobs",
            headers=alice,
            files={"file": ("job.txt", b"Python role")},
        )
        assert resume.status_code == job.status_code == 200
        resume_id, job_id = resume.json()["id"], job.json()["id"]

        assert client.get("/api/documents", headers=bob).json() == []
        assert (
            client.post(
                f"/api/analysis/{job_id}",
                headers=bob,
                params={"resume_id": resume_id},
            ).status_code
            == 404
        )

        analysis = client.post(
            f"/api/analysis/{job_id}",
            headers=alice,
            params={"resume_id": resume_id},
        )
        assert analysis.status_code == 200
        assert (
            client.post(
                "/api/chat",
                headers=bob,
                json={
                    "question": "What is missing?",
                    "resume_id": resume_id,
                    "job_id": job_id,
                    "analysis": analysis.json(),
                },
            ).status_code
            == 404
        )
        chat = client.post(
            "/api/chat",
            headers=alice,
            json={
                "question": "What is missing?",
                "resume_id": resume_id,
                "job_id": job_id,
                "analysis": analysis.json(),
            },
        )
        assert chat.status_code == 200



def test_production_configuration_accepts_cognito_without_audience() -> None:
    from app.config import validate_production_settings

    configured = cognito_settings(
        environment="production",
        llm_provider="bedrock",
        document_store="postgres",
        database_url="postgresql+psycopg://user:pass@db:5432/skillbridge",
        redis_url="redis://redis:6379/0",
        cors_origins="https://app.example.test",
        rate_limit_per_minute=30,
        max_request_size_mb=12,
    )

    assert configured.oidc_audience is None
    validate_production_settings(configured)


def test_production_cognito_requires_explicit_client_id() -> None:
    from app.config import validate_production_settings

    configured = cognito_settings(
        environment="production",
        llm_provider="bedrock",
        document_store="postgres",
        database_url="postgresql+psycopg://user:pass@db:5432/skillbridge",
        redis_url="redis://redis:6379/0",
        cors_origins="https://app.example.test",
        rate_limit_per_minute=30,
        max_request_size_mb=12,
        oidc_client_id=None,
        oidc_audience=COGNITO_CLIENT_ID,
    )

    with pytest.raises(RuntimeError, match="OIDC_CLIENT_ID"):
        validate_production_settings(configured)


def test_production_configuration_fails_startup_when_incomplete() -> None:
    from app.config import validate_production_settings

    incomplete = Settings(_env_file=None, environment="production")
    with pytest.raises(RuntimeError, match="Invalid production configuration"):
        validate_production_settings(incomplete)

    validate_production_settings(settings())
