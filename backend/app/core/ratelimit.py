from __future__ import annotations

import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config import settings


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Простое ограничение частоты запросов в памяти процесса (на IP)."""

    def __init__(self, app):
        super().__init__(app)
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    @staticmethod
    def _client_ip(request: Request) -> str:
        forwarded = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    async def dispatch(self, request: Request, call_next):
        if not settings.rate_limit_enabled or request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if (
            path.startswith("/api/health")
            or path == "/health"
            or path.startswith("/docs")
            or path.startswith("/openapi")
        ):
            return await call_next(request)
        is_auth = (
            path.startswith("/api/auth/telegram")
            or path.startswith("/api/auth/register")
            or (path == "/api/auth/login-link" and request.method == "POST")
            or path.startswith("/api/public/invitations")
        )
        bucket = "auth" if is_auth else "general"
        limit = (
            settings.rate_limit_auth_requests_per_minute
            if is_auth
            else settings.rate_limit_requests_per_minute
        )
        key = (bucket, self._client_ip(request))
        now = time.monotonic()
        events = self._events[key]
        while events and now - events[0] > 60.0:
            events.popleft()
        if len(events) >= limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Слишком много запросов. Попробуйте позже."},
                headers={"Retry-After": "60"},
            )
        events.append(now)
        # Периодическая уборка пустых корзин, чтобы словарь не рос бесконечно.
        if len(self._events) > 5000:
            for k in [k for k, v in self._events.items() if not v]:
                self._events.pop(k, None)
        return await call_next(request)
