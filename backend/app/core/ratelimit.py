"""In-memory sliding-window rate limiter (per process) for expensive endpoints (voice, documents).

Client addresses are hashed with a per-process random salt and kept only in memory for the window;
they are never logged or stored. Behind a trusted proxy (TRUST_PROXY_HEADERS=true) the first
X-Forwarded-For address is used.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

from app.core.config import get_settings

_SALT = os.urandom(16)


class RateLimiter:
    def __init__(self, limit: int, window_s: float = 60.0):
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if len(self._hits) > 10_000:  # drop idle keys
                for k in [k for k, v in self._hits.items() if not v]:
                    del self._hits[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_key(request: Request) -> str:
    addr = request.client.host if request.client else "unknown"
    if get_settings().trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            addr = fwd.split(",")[0].strip()
    return hashlib.sha256(_SALT + addr.encode()).hexdigest()[:24]


_media = RateLimiter(limit=0)


def media_limiter() -> RateLimiter:
    limit = get_settings().media_rate_limit_per_minute
    if _media.limit != limit:
        _media.limit = limit
    return _media


def limit_media(request: Request) -> None:
    if not media_limiter().allow(client_key(request)):
        raise HTTPException(429, {"code": "rate_limited", "message_ar": "طلبات كثيرة، حاول بعد دقيقة.",
                                  "message_en": "Too many requests, try again in a minute."},
                            headers={"Retry-After": "60"})
