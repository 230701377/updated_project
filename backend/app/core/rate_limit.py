"""In-process fixed-window rate limiter (per client address).

Limit: ``RATE_LIMIT_PER_MIN`` requests per minute to every route, and
``LOGIN_RATE_LIMIT_PER_MIN`` to ``/auth/login``. ``/health`` and the API docs
are exempt. State is kept in this process: with several workers each worker
has its own counter. Set ``RATE_LIMIT_ENABLED=false`` to turn it off.
"""
from __future__ import annotations

import threading
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.config import settings

_WINDOW_SECONDS = 60.0


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app):
        super().__init__(app)
        self._lock = threading.Lock()
        self._hits: dict[str, tuple[float, int]] = {}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def _check(self, key: str, limit: int, now: float) -> int:
        """Count one hit. Returns 0 if allowed, else seconds to wait."""
        with self._lock:
            window_start, count = self._hits.get(key, (now, 0))
            if now - window_start >= _WINDOW_SECONDS:
                window_start, count = now, 0
            count += 1
            self._hits[key] = (window_start, count)
            # Drop old keys now and then so the dict cannot grow without bound.
            if len(self._hits) > 10000:
                for k in [k for k, (s, _) in self._hits.items()
                          if now - s >= _WINDOW_SECONDS]:
                    self._hits.pop(k, None)
            if count > limit:
                return max(1, int(_WINDOW_SECONDS - (now - window_start)) + 1)
            return 0

    async def dispatch(self, request, call_next):
        if not getattr(settings, "RATE_LIMIT_ENABLED", True):
            return await call_next(request)
        path = request.url.path
        if path in ("/health", "/") or path.endswith(
            ("/docs", "/redoc", "/openapi.json")
        ):
            return await call_next(request)
        client = request.client.host if request.client else "unknown"
        is_login = path.rstrip("/").endswith("/auth/login")
        limit = (
            settings.LOGIN_RATE_LIMIT_PER_MIN if is_login
            else settings.RATE_LIMIT_PER_MIN
        )
        if limit <= 0:
            return await call_next(request)
        key = f"{client}:{'login' if is_login else 'api'}"
        wait = self._check(key, limit, time.monotonic())
        if wait:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Try again later."},
                headers={"Retry-After": str(wait)},
            )
        return await call_next(request)
