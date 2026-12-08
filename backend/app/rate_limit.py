from __future__ import annotations

import threading
import time
from collections import deque
from fastapi import HTTPException, Request, status


class SlidingWindowLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by scope + client key."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, bucket: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._hits) > 10_000:
                # Prune stale buckets periodically to cap RAM usage
                stale = [
                    k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff
                ]
                for k in stale:
                    self._hits.pop(k, None)

            dq = self._hits.setdefault(bucket, deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - dq[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Rate limit exceeded. Try again in {retry_after}s.",
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)


rate_limiter = SlidingWindowLimiter()


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    real_ip = request.headers.get("x-real-ip", "")
    if real_ip:
        return real_ip.strip()[:64]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"
