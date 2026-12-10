"""FastAPI identity dependencies.

In development/test an explicit loopback-only identity seam is available so the
local demo and offline tests do not need an identity provider.  Everywhere else
the authenticated owner comes exclusively from a verified OIDC bearer token.
"""

from __future__ import annotations

from ipaddress import ip_address
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request

from .auth import (
    AuthenticationError,
    AuthenticationUnavailable,
    Identity,
    OIDCVerifier,
)
from .config import Settings, get_settings

_MAX_SUBJECT_LENGTH = 256


def _settings() -> Settings:
    # Resolved through the module so tests can patch configuration per request.
    return get_settings()


def _development_identity(
    request: Request,
    development_user: str,
    settings: Settings,
) -> Identity:
    try:
        loopback = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        loopback = False
    if not loopback or any(
        header in request.headers
        for header in (
            "forwarded",
            "x-forwarded-for",
            "x-forwarded-host",
            "x-forwarded-proto",
            "x-real-ip",
        )
    ):
        raise HTTPException(
            status_code=403,
            detail="Development identity requires a direct loopback connection.",
        )
    owner_id = development_user.strip()
    if not owner_id:
        raise HTTPException(status_code=400, detail="Development identity cannot be blank.")
    if len(owner_id) > _MAX_SUBJECT_LENGTH or "\x00" in owner_id:
        raise HTTPException(status_code=400, detail="Development identity is invalid.")
    return Identity(subject=owner_id, issuer="development", claims={"sub": owner_id})


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip() or " " in token.strip():
        raise HTTPException(status_code=401, detail="Authentication required.")
    return token.strip()


def _verify(verifier: OIDCVerifier | None, token: str) -> Identity:
    if verifier is None:
        raise AuthenticationUnavailable()
    try:
        return verifier.verify(token)
    except AuthenticationUnavailable as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail="Authentication is temporarily unavailable.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def get_current_identity(
    request: Request,
    development_user: Annotated[
        str | None,
        Header(alias="X-Development-User", min_length=1, max_length=128),
    ] = None,
) -> Identity:
    settings = _settings()
    token = _bearer_token(request)
    if token is not None:
        # A supplied token is always verified; it never falls back to dev identity.
        return _verify(getattr(request.app.state, "oidc_verifier", None), token)
    if settings.development_identity_active:
        return _development_identity(
            request,
            development_user if development_user is not None else "development-user",
            settings,
        )
    if not settings.oidc_configured:
        raise HTTPException(
            status_code=503,
            detail="Authenticated identity is not configured.",
        )
    raise HTTPException(
        status_code=401,
        detail="Authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_optional_identity(
    request: Request,
    development_user: Annotated[
        str | None,
        Header(alias="X-Development-User", min_length=1, max_length=128),
    ] = None,
) -> Identity | None:
    """Resolve an identity when present, for per-IP rate limiting fallbacks."""
    settings = _settings()
    token = _bearer_token(request)
    if token is not None:
        return _verify(getattr(request.app.state, "oidc_verifier", None), token)
    if settings.development_identity_active:
        try:
            return _development_identity(
                request,
                development_user if development_user is not None else "development-user",
                settings,
            )
        except HTTPException:
            # Optional resolution: the required dependency will reject the request.
            return None
    return None


def get_current_owner_id(
    identity: Annotated[Identity, Depends(get_current_identity)],
) -> str:
    return identity.subject
