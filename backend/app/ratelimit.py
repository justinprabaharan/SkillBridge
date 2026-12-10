"""Rate limiting for expensive API routes.

``SlidingWindowRateLimiter`` is the single-process development guardrail.
``RedisRateLimiter`` is the shared, atomic implementation used in production; it
fails closed (503) when Redis is unreachable so a shared deployment can never
silently become unlimited.
"""

from __future__ import annotations

from collections import deque
import logging
from threading import Lock
from time import monotonic
from typing import Mapping, Protocol
from uuid import uuid4

from redis import Redis
from redis.exceptions import RedisError

from .config import Settings

logger = logging.getLogger(__name__)

_KEY_PREFIX = "skillbridge:ratelimit"

# Atomic sliding window.  Uses the Redis server clock so multiple instances agree.
_SLIDING_WINDOW_SCRIPT = """
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  if oldest[2] then
    local wait = tonumber(oldest[2]) + window - now
    return math.max(1, math.ceil(wait / 1000))
  end
  return 1
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window)
return -1
"""


class RateLimiterUnavailable(RuntimeError):
    """The shared rate-limit store cannot decide whether a request is allowed."""


class RateLimiter(Protocol):
    def retry_after(self, key: str, limit: int) -> float | None: ...

    def close(self) -> None: ...


class SlidingWindowRateLimiter:
    """Per-process sliding window; adequate only for a single instance."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        if type(limit) is not int or limit < 1:
            raise ValueError("The rate limit must be a positive integer.")
        if window_seconds <= 0:
            raise ValueError("The rate-limit window must be positive.")
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = {}
        self._lock = Lock()

    def retry_after(self, key: str, limit: int | None = None) -> float | None:
        """Record an event; return seconds to wait when the limit is exceeded."""
        effective_limit = self.limit if limit is None else limit
        if effective_limit <= 0:
            return None
        now = monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= effective_limit:
                return max(0.001, events[0] + self.window_seconds - now)
            events.append(now)
            self._prune(cutoff)
            return None

    def _prune(self, cutoff: float) -> None:
        # Keep memory bounded without a background task.
        if len(self._events) <= 1024:
            return
        for key in list(self._events):
            events = self._events[key]
            if not events or events[-1] <= cutoff:
                del self._events[key]

    def close(self) -> None:
        with self._lock:
            self._events.clear()


class RedisRateLimiter:
    """Atomic shared sliding window backed by Redis."""

    def __init__(self, client: Redis, window_seconds: float = 60.0) -> None:
        if window_seconds <= 0:
            raise ValueError("The rate-limit window must be positive.")
        self.client = client
        self.window_seconds = window_seconds
        self._script = client.register_script(_SLIDING_WINDOW_SCRIPT)

    def retry_after(self, key: str, limit: int) -> float | None:
        if limit <= 0:
            return None
        try:
            result = self._script(
                keys=[f"{_KEY_PREFIX}:{key}"],
                args=[
                    int(self.window_seconds * 1000),
                    int(limit),
                    f"{uuid4()}",
                ],
            )
        except RedisError as exc:
            logger.error("Rate-limit store failed: %s", type(exc).__name__)
            raise RateLimiterUnavailable("The rate-limit store is unavailable.") from exc
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Rate-limit script failed: %s", type(exc).__name__)
            raise RateLimiterUnavailable("The rate-limit store is unavailable.") from exc
        value = int(result)
        return None if value < 0 else max(1.0, float(value))

    def ping(self) -> bool:
        try:
            return bool(self.client.ping())
        except RedisError:
            return False

    def close(self) -> None:
        try:
            self.client.close()
        except RedisError:  # pragma: no cover - close is best effort
            logger.warning("Rate-limit client close failed.")


def build_redis_client(settings: Settings) -> Redis:
    if settings.redis_url is None or not settings.redis_url.get_secret_value().strip():
        raise ValueError("REDIS_URL is required for Redis rate limiting.")
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=settings.redis_timeout_seconds,
        socket_timeout=settings.redis_timeout_seconds,
        health_check_interval=30,
        decode_responses=False,
    )


def build_rate_limiter(settings: Settings) -> RateLimiter | None:
    """Build the shared limiter when Redis is configured, else the memory one."""
    categories = ("upload", "analysis", "chat", "anonymous", "default")
    if any(settings.rate_limit_for(category) > 0 for category in categories):
        if settings.redis_url is not None and settings.redis_url.get_secret_value().strip():
            return RedisRateLimiter(
                build_redis_client(settings), settings.rate_limit_window_seconds
            )
        if settings.is_production:
            raise RuntimeError("Production rate limiting requires Redis.")
        return SlidingWindowRateLimiter(
            max(settings.rate_limit_for(category) for category in categories),
            settings.rate_limit_window_seconds,
        )
    if settings.redis_url is not None and settings.redis_url.get_secret_value().strip():
        # Redis configured but every category is disabled: keep the store for readiness.
        return None
    return None


def rate_limit_categories(settings: Settings) -> Mapping[str, int]:
    return {
        category: settings.rate_limit_for(category)
        for category in ("upload", "analysis", "chat", "anonymous", "default")
    }
