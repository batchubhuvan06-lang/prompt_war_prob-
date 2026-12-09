"""Simple in-memory sliding-window rate limiter."""

from collections import defaultdict, deque
from threading import Lock
import time
from fastapi import HTTPException, Request


class RateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, key: str) -> None:
        """Record a request for key or raise HTTP 429 if limit is exceeded."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                raise HTTPException(
                    status_code=429,
                    detail="Rate limit exceeded. Please wait before trying again.",
                )
            bucket.append(now)
            # Prune other stale buckets occasionally to bound memory usage.
            if len(self._buckets) > 1024:
                stale_keys = [
                    k for k, q in self._buckets.items() if not q or q[-1] < cutoff
                ]
                for stale_key in stale_keys:
                    del self._buckets[stale_key]

    def reset(self) -> None:
        """Clear all tracked buckets (useful for tests)."""
        with self._lock:
            self._buckets.clear()


def _extract_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "").strip()
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


def rate_limit_dependency(scope: str):
    """Create a FastAPI dependency enforcing rate limits per client IP and scope."""

    def _enforce(request: Request) -> None:
        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            return
        client_ip = _extract_client_ip(request)
        limiter.check(f"{scope}:{client_ip}")

    return _enforce
