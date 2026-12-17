"""Thread-safe in-memory sliding-window rate limiter for auth reset endpoints."""

from __future__ import annotations

from collections import deque
import math
import threading
import time

from fastapi import Request

from app.core.config import get_settings
from app.core.exceptions import RateLimitError
from app.schemas.auth import ForgotPasswordRequest


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window request limiter keyed by caller identity."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def reset(self) -> None:
        """Clear all recorded rate-limit timestamps (used in automated tests)."""
        with self._lock:
            self._buckets.clear()

    def check_and_consume(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        now: float | None = None,
    ) -> None:
        """Record one request for key or raise RateLimitError (HTTP 429) if throttled."""
        if limit < 1 or window_seconds < 1:
            raise ValueError("limit and window_seconds must be positive integers.")

        current_time = time.monotonic() if now is None else float(now)
        cutoff = current_time - float(window_seconds)

        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + float(window_seconds)) - current_time))
                raise RateLimitError(
                    "Too many password reset requests. Please try again later.",
                    retry_after_seconds=retry_after,
                )

            bucket.append(current_time)


password_reset_rate_limiter = SlidingWindowRateLimiter()


def extract_client_ip(request: Request | None) -> str:
    """Extract direct client host IP safely without trusting unverified proxy headers."""
    if request is not None and request.client is not None and request.client.host:
        return str(request.client.host)
    return "unknown"


def check_forgot_password_rate_limit(
    *,
    client_ip: str,
    normalized_email: str,
    limiter: SlidingWindowRateLimiter = password_reset_rate_limiter,
    now: float | None = None,
) -> None:
    """Enforce per-IP and per-email limits for password reset requests."""
    settings = get_settings()
    limit = settings.PASSWORD_RESET_RATE_LIMIT_REQUESTS
    window = settings.PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS

    limiter.check_and_consume(
        f"forgot:ip:{client_ip}",
        limit=limit,
        window_seconds=window,
        now=now,
    )
    limiter.check_and_consume(
        f"forgot:email:{normalized_email}",
        limit=limit,
        window_seconds=window,
        now=now,
    )


def check_reset_token_rate_limit(
    *,
    client_ip: str,
    limiter: SlidingWindowRateLimiter = password_reset_rate_limiter,
    now: float | None = None,
) -> None:
    """Enforce per-IP rate limiting on token validation and password submission."""
    settings = get_settings()
    limit = max(settings.PASSWORD_RESET_RATE_LIMIT_REQUESTS * 2, 10)
    window = settings.PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS

    limiter.check_and_consume(
        f"reset:ip:{client_ip}",
        limit=limit,
        window_seconds=window,
        now=now,
    )


def require_forgot_password_rate_limit(
    request: Request,
    payload: ForgotPasswordRequest,
) -> ForgotPasswordRequest:
    """FastAPI dependency enforcing per-IP and per-email forgot-password throttling."""
    check_forgot_password_rate_limit(
        client_ip=extract_client_ip(request),
        normalized_email=payload.email.strip().lower(),
    )
    return payload


def require_reset_token_rate_limit(request: Request) -> None:
    """FastAPI dependency enforcing per-IP throttling on token validation and reset."""
    check_reset_token_rate_limit(client_ip=extract_client_ip(request))
