"""Redis-backed, cross-worker fixed-window rate limits.

Development may explicitly omit REDIS_URL; production settings reject that
configuration. Redis failures fail closed in every configured deployment.
"""

import hashlib
import hmac
from typing import Protocol

from fastapi import HTTPException, Request, status
from redis import Redis

from app.config import settings


class RateLimitStore(Protocol):
    def consume(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]: ...


class RedisRateLimitStore:
    _SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""

    def __init__(self, redis_url: str):
        self.client = Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)

    def ping(self) -> bool:
        return bool(self.client.ping())

    def consume(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        count, ttl = self.client.eval(self._SCRIPT, 1, key, window_seconds)
        return int(count) <= limit, max(int(ttl), 1)


_store: RateLimitStore | None = None


def get_rate_limit_store() -> RateLimitStore | None:
    global _store
    if not settings.REDIS_URL:
        return None
    if _store is None:
        _store = RedisRateLimitStore(settings.REDIS_URL)
    return _store


def validate_rate_limit_backend() -> None:
    store = get_rate_limit_store()
    if store is None or not store.ping():
        raise RuntimeError("Shared rate-limit service is unavailable")


def _fingerprint(value: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def _consume(store: RateLimitStore, scope: str, identity: str, limit: int) -> None:
    key = f"hidden-scroll:rate:{scope}:{_fingerprint(identity)}"
    try:
        allowed, retry_after = store.consume(key, limit, settings.RATE_LIMIT_WINDOW_SECONDS)
    except Exception as exc:
        # Never include backend error text, URLs, or credentials in logs/responses.
        import logging

        logging.getLogger("app.rate_limit").error(
            "rate_limit_backend_unavailable",
            extra={"event": "rate_limit_backend_unavailable", "exception_type": type(exc).__name__},
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable.",
            headers={"Retry-After": str(max(retry_after if "retry_after" in locals() else 5, 1))},
        ) from None
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please retry later.",
            headers={"Retry-After": str(retry_after)},
        )


def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    identity: str | None,
    limit: int,
    store: RateLimitStore | None,
    include_ip: bool = True,
) -> None:
    if store is None:
        # Only development/test settings can omit the shared backend.
        if settings.ENVIRONMENT.lower() == "production":
            raise HTTPException(status_code=503, detail="Request protection is unavailable.")
        return
    ip = request.client.host if request.client else "unknown"
    if include_ip:
        _consume(store, f"{scope}:ip", ip, limit)
    if identity is not None:
        _consume(store, f"{scope}:identity", identity, limit)

