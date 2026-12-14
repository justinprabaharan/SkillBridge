"""Transport and logging hardening helpers.

Kept deliberately small and dependency-free so the same rules apply to
development and deployment: redact bearer tokens from logs, honour forwarded
addresses only from explicitly trusted proxies, and add conservative response
headers.
"""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network
from typing import Any, Awaitable, Callable

from fastapi import Request
from starlette.responses import JSONResponse

_TOKEN_PATTERN = re.compile(
    r"(?i)\b(bearer\s+)[A-Za-z0-9\-._~+/]+=*"
)
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
_SECRET_QUERY_PATTERN = re.compile(
    r"(?i)((?:access_token|id_token|refresh_token|token|api_key|password)=)[^&\s\"']+"
)


class SensitiveDataFilter(logging.Filter):
    """Redact credentials that could otherwise reach application logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive formatting guard
            return True
        redacted = _TOKEN_PATTERN.sub(r"\1[REDACTED]", message)
        redacted = _JWT_PATTERN.sub("[REDACTED]", redacted)
        redacted = _SECRET_QUERY_PATTERN.sub(r"\1[REDACTED]", redacted)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def install_sensitive_data_filter() -> None:
    """Attach the redaction filter to root and server loggers (idempotent)."""
    for name in ("", "uvicorn", "uvicorn.access", "uvicorn.error", "app"):
        logger = logging.getLogger(name)
        if not any(isinstance(item, SensitiveDataFilter) for item in logger.filters):
            logger.addFilter(SensitiveDataFilter())
        for handler in logger.handlers:
            if not any(
                isinstance(item, SensitiveDataFilter) for item in handler.filters
            ):
                handler.addFilter(SensitiveDataFilter())


def _trusted_networks(
    trusted_proxies: frozenset[str],
) -> tuple[IPv4Network | IPv6Network, ...]:
    networks: list[IPv4Network | IPv6Network] = []
    for entry in trusted_proxies:
        try:
            networks.append(ip_network(entry, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _is_trusted(value: str, networks: tuple[IPv4Network | IPv6Network, ...]) -> bool:
    try:
        address = ip_address(value)
    except ValueError:
        return False
    return any(address in network for network in networks)


def _strip_forwarded_port(value: str) -> str:
    """Drop an optional port from an address in a forwarded header.

    CloudFront sets ``CloudFront-Viewer-Address`` as ``address:port`` (or
    ``[IPv6]:port``).  The proxy rewrites ``X-Forwarded-For`` from that header
    so the API never sees a viewer-supplied value, but the port still has to be
    removed before the address can be trusted or compared.
    """
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return value
        remainder = value[end + 1 :]
        if not remainder or (remainder.startswith(":") and remainder[1:].isdigit()):
            return value[1:end]
        return value
    host, separator, port = value.partition(":")
    if separator and host and port.isdigit():
        return host
    return value


def resolve_client_ip(request: Request, trusted_proxies: frozenset[str]) -> str:
    """Return the direct peer, honouring X-Forwarded-For only from trusted proxies."""
    peer = request.client.host if request.client is not None else "unknown"
    networks = _trusted_networks(trusted_proxies)
    if not networks or not _is_trusted(peer, networks):
        return peer
    forwarded = request.headers.get("x-forwarded-for")
    if not forwarded:
        return peer
    # Walk right-to-left and skip addresses that are themselves trusted proxies.
    for entry in reversed(forwarded.split(",")):
        candidate = _strip_forwarded_port(entry.strip())
        if not candidate:
            continue
        try:
            ip_address(candidate)
        except ValueError:
            continue
        if not _is_trusted(candidate, networks):
            return candidate
    return peer


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


class RequestSizeLimitMiddleware:
    """Enforce a hard request-body limit, including chunked requests.

    Content-Length is checked first, then the body is read only up to the
    configured limit.  Requests without a declared length therefore cannot
    bypass the limit.  Rejections close the connection because the remainder of
    an oversized body is intentionally not drained.
    """

    def __init__(self, app: Any, *, max_bytes: int) -> None:
        if max_bytes < 1:
            raise ValueError("The request size limit must be positive.")
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Message, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                length = int(declared)
            except ValueError:
                await self._reject(
                    scope, receive, send, 400, "Invalid Content-Length header."
                )
                return
            if length < 0:
                await self._reject(
                    scope, receive, send, 400, "Invalid Content-Length header."
                )
                return
            if length > self.max_bytes:
                await self._reject(
                    scope, receive, send, 413, "Request is too large."
                )
                return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if chunk:
                body.extend(chunk)
                if len(body) > self.max_bytes:
                    await self._reject(
                        scope, receive, send, 413, "Request is too large."
                    )
                    return
            if not message.get("more_body", False):
                break
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {
                    "type": "http.request",
                    "body": bytes(body),
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _reject(
        scope: Message,
        receive: Receive,
        send: Send,
        status_code: int,
        detail: str,
    ) -> None:
        response = JSONResponse(
            {"detail": detail},
            status_code=status_code,
            headers={
                "Connection": "close",
                "X-Content-Type-Options": "nosniff",
            },
        )
        await response(scope, receive, send)
