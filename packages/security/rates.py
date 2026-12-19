"""
Request rate limiting.

SecurityMiddleware calls `rate_limiter.check()` for every API request. Sensitive
authentication endpoints have their own strict per-IP limit; everything else shares the
general limit from settings (`rate_limit_requests` per `rate_limit_period` seconds), counted
per signed-in session, or per IP address for anonymous callers.

Counters live in Redis so all API instances share them. If Redis is unreachable each
process counts on its own, which is looser but never switches the limit off.

`request.client.host` is the real caller only when uvicorn is told which proxies to trust
(`--proxy-headers --forwarded-allow-ips ...`, see Dockerfile).
"""

import logging
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from fastapi import Request

from packages.config import get_settings

settings = get_settings()
logger = logging.getLogger("security.rates")

# path -> (requests, window in seconds)
ENDPOINT_LIMITS: Dict[str, Tuple[int, int]] = {
    "/api/v1/auth/login": (20, 15 * 60),
    "/api/v1/auth/register": (10, 60 * 60),
    "/api/v1/auth/signup": (10, 60 * 60),
    "/api/v1/auth/forgot-password": (10, 60 * 60),
    "/api/v1/auth/reset-password": (10, 60 * 60),
    "/api/v1/auth/verify-email": (20, 60 * 60),
    "/api/v1/auth/mfa/enable": (20, 15 * 60),
    "/api/v1/auth/mfa/disable": (20, 15 * 60),
    "/api/v1/auth/refresh": (120, 15 * 60),
}

# Probes and scrapers must keep working, and Stripe retries from shared addresses.
EXEMPT_PATHS = {"/health", "/ready", "/metrics", "/api/v1/billing/webhook"}


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int

    def headers(self) -> Dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
        }
        if not self.allowed:
            headers["Retry-After"] = str(self.retry_after)
        return headers


class RateLimiter:
    """Fixed-window request counter."""

    MAX_LOCAL_KEYS = 50_000

    def __init__(self) -> None:
        self._redis = None
        self._local: Dict[str, int] = {}

    def _client(self):
        if self._redis is None:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(
                settings.redis_url, socket_connect_timeout=0.5, socket_timeout=0.5
            )
        return self._redis

    @staticmethod
    def _caller(request: Request, per_session: bool) -> str:
        client_ip = "ip:" + (request.client.host if request.client else "unknown")
        if not per_session:
            return client_ip

        token = ""
        authorization = request.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            token = authorization[7:].strip()
        elif request.cookies.get("access_token"):
            token = request.cookies.get("access_token", "").strip()

        if token:
            try:
                from packages.auth.tokens import decode_token

                payload = decode_token(token)
                user_id = getattr(payload, "sub", None) or (
                    payload.get("sub") if isinstance(payload, dict) else None
                )
                if user_id:
                    return f"u:{user_id}"
            except Exception:
                # Forged or expired tokens fall back to the caller IP and never get a fresh bucket.
                return client_ip

        return client_ip

    async def check(self, request: Request) -> Optional[RateLimitResult]:
        """Count this request. Returns None when no limit applies to it."""
        path = request.url.path.rstrip("/")
        if not settings.rate_limit_enabled or request.method == "OPTIONS" or path in EXEMPT_PATHS:
            return None

        strict = ENDPOINT_LIMITS.get(path)
        if strict:
            limit, window = strict
            scope, caller = path, self._caller(request, per_session=False)
        else:
            limit, window = settings.rate_limit_requests, settings.rate_limit_period
            scope, caller = "api", self._caller(request, per_session=True)

        now = int(time.time())
        bucket = now // window
        count = await self._increment(f"ratelimit:{scope}:{caller}:{bucket}", window)
        return RateLimitResult(
            allowed=count <= limit,
            limit=limit,
            remaining=max(0, limit - count),
            retry_after=(bucket + 1) * window - now,
        )

    async def _increment(self, key: str, window: int) -> int:
        try:
            async with self._client().pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window)
                count, _ = await pipe.execute()
            return int(count)
        except Exception as exc:
            logger.warning("Rate limiter cannot reach Redis, counting in this process: %s", exc)
            self._redis = None
            if len(self._local) >= self.MAX_LOCAL_KEYS:
                self._local.clear()
            self._local[key] = self._local.get(key, 0) + 1
            return self._local[key]


rate_limiter = RateLimiter()


def get_rate_limiter() -> RateLimiter:
    return rate_limiter
