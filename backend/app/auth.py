"""Standards-based OIDC/JWT authentication primitives.

The application never issues tokens or manages passwords.  It verifies
asymmetric JWT access tokens against a configured issuer's JWKS endpoint, so any
hosted OIDC identity provider can be plugged in through configuration.

Nothing here trusts a user id from a request header: the owner identity is the
verified ``sub`` claim.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Any, Mapping

import httpx
import jwt
from jwt import PyJWK

from .config import Settings

_ASYMMETRIC_KEY_TYPES = frozenset({"RSA", "EC", "OKP"})
_REQUIRED_GENERIC_CLAIMS = ("exp", "iat", "iss", "aud", "sub")
# Cognito access tokens carry client_id (not aud) and must be access tokens.
_REQUIRED_COGNITO_CLAIMS = ("exp", "iat", "iss", "sub", "client_id", "token_use")


class AuthenticationError(Exception):
    """A token is missing, malformed, expired or not verifiable."""

    status_code = 401
    detail = "Authentication required."


class AuthenticationUnavailable(AuthenticationError):
    """Authentication cannot be performed (misconfiguration or JWKS outage)."""

    status_code = 503
    detail = "Authenticated identity is not configured."


@dataclass(frozen=True)
class Identity:
    subject: str
    issuer: str
    claims: Mapping[str, Any]


@dataclass(frozen=True)
class _CachedKeys:
    keys: Mapping[str, PyJWK]
    fetched_at: float


class JWKSCache:
    """Thread-safe JWKS cache with TTL, rotation refetch and bounded timeouts."""

    def __init__(
        self,
        jwks_uri: str,
        *,
        algorithms: list[str],
        cache_seconds: float = 300,
        timeout_seconds: float = 5,
        client: httpx.Client | None = None,
    ) -> None:
        if not jwks_uri.startswith("https://") and not jwks_uri.startswith("http://"):
            raise ValueError("The JWKS URI must be an HTTP(S) URL.")
        self.jwks_uri = jwks_uri
        self.algorithms = tuple(algorithms)
        self.cache_seconds = cache_seconds
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None
        self._cache: _CachedKeys | None = None
        self._lock = Lock()
        self._rotation_refresh_at = 0.0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get(self, key_id: str | None) -> PyJWK:
        keys = self._current_keys()
        if key_id is not None and key_id in keys:
            return keys[key_id]
        # Unknown kid may mean key rotation; refetch once, throttled by the cache TTL.
        keys = self._refresh(force=key_id is not None)
        if key_id is None:
            if len(keys) != 1:
                raise AuthenticationError("Token key id is required.")
            return next(iter(keys.values()))
        key = keys.get(key_id)
        if key is None:
            raise AuthenticationError("Token signing key is not trusted.")
        return key

    def _current_keys(self) -> Mapping[str, PyJWK]:
        cache = self._cache
        if cache is not None and monotonic() - cache.fetched_at < self.cache_seconds:
            return cache.keys
        return self._refresh(force=False)

    def _refresh(self, *, force: bool) -> Mapping[str, PyJWK]:
        with self._lock:
            now = monotonic()
            cache = self._cache
            if cache is not None:
                fresh = now - cache.fetched_at < self.cache_seconds
                if fresh and not force:
                    return cache.keys
                # Allow prompt key rotation but never let an unknown ``kid``
                # hammer the identity provider more than once every few seconds.
                if force and cache is not None and now - self._rotation_refresh_at < 10:
                    return cache.keys
            if force:
                self._rotation_refresh_at = now
            try:
                response = self._client.get(self.jwks_uri)
                response.raise_for_status()
                if len(response.content) > 1_000_000:
                    raise AuthenticationUnavailable(
                        "The identity provider signing keys response is too large."
                    )
                document = response.json()
            except AuthenticationUnavailable:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                if cache is not None:
                    # Serve the last known good keys rather than failing every request.
                    return cache.keys
                raise AuthenticationUnavailable(
                    "The identity provider signing keys are unavailable."
                ) from exc
            raw_keys = document.get("keys") if isinstance(document, dict) else None
            if not isinstance(raw_keys, list) or not raw_keys:
                raise AuthenticationUnavailable(
                    "The identity provider returned no signing keys."
                )
            keys: dict[str, PyJWK] = {}
            singleton: PyJWK | None = None
            for raw_key in raw_keys:
                if not isinstance(raw_key, dict):
                    continue
                if raw_key.get("kty") not in _ASYMMETRIC_KEY_TYPES:
                    continue
                if raw_key.get("use", "sig") != "sig":
                    continue
                try:
                    parsed = PyJWK(raw_key)
                except (jwt.PyJWTError, ValueError, KeyError):
                    continue
                key_id = raw_key.get("kid")
                if isinstance(key_id, str) and key_id:
                    keys[key_id] = parsed
                elif singleton is None:
                    singleton = parsed
            if singleton is not None and len(keys) == 0:
                keys[""] = singleton
            if not keys:
                raise AuthenticationUnavailable(
                    "The identity provider returned no usable signing keys."
                )
            self._cache = _CachedKeys(keys=keys, fetched_at=now)
            return keys

    def clear(self) -> None:
        with self._lock:
            self._cache = None
            self._rotation_refresh_at = 0.0


class OIDCVerifier:
    def __init__(self, settings: Settings, *, jwks: JWKSCache | None = None) -> None:
        if not settings.oidc_configured:
            if settings.oidc_provider_mode == "cognito":
                raise AuthenticationUnavailable(
                    "OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_JWKS_URI are required."
                )
            raise AuthenticationUnavailable(
                "OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URI are required."
            )
        assert settings.oidc_issuer is not None
        assert settings.oidc_jwks_uri is not None
        self.provider = settings.oidc_provider_mode
        self.issuer = settings.oidc_issuer
        self.audience = (settings.oidc_audience or "").strip()
        self.client_id = (settings.oidc_client_id or "").strip()
        if self.provider == "cognito":
            if not self.client_id:
                raise AuthenticationUnavailable("OIDC_CLIENT_ID is required for Cognito.")
        elif not self.audience:
            raise AuthenticationUnavailable("OIDC_AUDIENCE is required for generic OIDC.")
        self.algorithms = tuple(settings.allowed_oidc_algorithms)
        if not self.algorithms:
            raise AuthenticationUnavailable("No permitted signing algorithm is configured.")
        if any(
            algorithm.lower() == "none" or algorithm.startswith("HS")
            for algorithm in self.algorithms
        ):
            raise AuthenticationUnavailable(
                "Only asymmetric signing algorithms are permitted."
            )
        self.leeway = settings.oidc_leeway_seconds
        self.jwks = jwks or JWKSCache(
            settings.oidc_jwks_uri,
            algorithms=list(self.algorithms),
            cache_seconds=settings.oidc_jwks_cache_seconds,
            timeout_seconds=settings.oidc_http_timeout_seconds,
        )

    def close(self) -> None:
        self.jwks.close()

    def verify(self, token: str) -> Identity:
        if not token or not token.strip():
            raise AuthenticationError("A bearer token is required.")
        if len(token) > 8192:
            raise AuthenticationError("The bearer token is too large.")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthenticationError("The token is malformed.") from exc
        algorithm = header.get("alg")
        if not isinstance(algorithm, str) or algorithm not in self.algorithms:
            raise AuthenticationError("The token signing algorithm is not permitted.")
        key_id = header.get("kid")
        if key_id is not None and not isinstance(key_id, str):
            raise AuthenticationError("The token key id is malformed.")
        signing_key = self.jwks.get(key_id)
        try:
            if self.provider == "cognito":
                # Cognito access tokens have client_id instead of aud.  Audience
                # verification stays disabled only for this explicit mode; the
                # client_id claim is checked below, and token_use prevents an ID
                # token from being used as an API bearer token.
                claims = jwt.decode(
                    token,
                    key=signing_key.key,
                    algorithms=list(self.algorithms),
                    issuer=self.issuer,
                    leeway=self.leeway,
                    options={
                        "require": list(_REQUIRED_COGNITO_CLAIMS),
                        "verify_signature": True,
                        "verify_exp": True,
                        "verify_nbf": True,
                        "verify_iat": True,
                        "verify_aud": False,
                        "verify_iss": True,
                    },
                )
            else:
                claims = jwt.decode(
                    token,
                    key=signing_key.key,
                    algorithms=list(self.algorithms),
                    audience=self.audience,
                    issuer=self.issuer,
                    leeway=self.leeway,
                    options={
                        "require": list(_REQUIRED_GENERIC_CLAIMS),
                        "verify_signature": True,
                        "verify_exp": True,
                        "verify_nbf": True,
                        "verify_iat": True,
                        "verify_aud": True,
                        "verify_iss": True,
                    },
                )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("The token has expired.") from exc
        except jwt.ImmatureSignatureError as exc:
            raise AuthenticationError("The token is not valid yet.") from exc
        except jwt.InvalidAudienceError as exc:
            raise AuthenticationError("The token audience is not permitted.") from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthenticationError("The token issuer is not trusted.") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError("The token could not be verified.") from exc
        if self.provider == "cognito":
            if claims.get("token_use") != "access":
                raise AuthenticationError("Only access tokens are accepted.")
            token_client_id = claims.get("client_id")
            if not isinstance(token_client_id, str) or not hmac.compare_digest(
                token_client_id, self.client_id
            ):
                raise AuthenticationError("The token client is not permitted.")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise AuthenticationError("The token has no usable subject.")
        issuer = claims.get("iss")
        return Identity(
            subject=subject.strip(),
            issuer=issuer if isinstance(issuer, str) else self.issuer,
            claims=claims,
        )


def build_oidc_verifier(settings: Settings) -> OIDCVerifier | None:
    """Build the verifier, or return None when OIDC is not configured."""
    if not settings.oidc_configured:
        return None
    return OIDCVerifier(settings)
