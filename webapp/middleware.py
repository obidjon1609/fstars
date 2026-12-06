from collections import deque
import logging
import time
from typing import Any
from aiohttp import web

from webapp.auth import AuthError
from webapp.schemas import ApiError


logger = logging.getLogger(__name__)


class RateLimiter:
    """In-memory sliding-window rate limiter with bounded bucket cleanup."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._last_prune = time.monotonic()

    def check(self, key: str) -> bool:
        now = time.monotonic()
        if now - self._last_prune > self.window_seconds:
            self._prune(now)
        bucket = self._buckets.setdefault(key, deque())
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        stale = [
            k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff
        ]
        for k in stale:
            self._buckets.pop(k, None)
        self._last_prune = now


def json_error(code: str, message: str, status: int = 400) -> web.Response:
    return web.json_response(
        {"ok": False, "error": {"code": code, "message": message}},
        status=status,
    )


@web.middleware
async def api_middleware(
    request: web.Request, handler: Any
) -> web.StreamResponse:
    start = time.monotonic()
    try:
        response = await handler(request)
    except AuthError as exc:
        response = json_error(exc.code, exc.message, status=exc.status)
    except ApiError as exc:
        response = json_error(exc.code, exc.message, status=exc.status)
    except web.HTTPException as exc:
        if request.path.startswith("/api/"):
            response = json_error(
                f"http_{exc.status}", exc.reason or "So‘rov xatosi", status=exc.status
            )
        else:
            raise
    except Exception:
        logger.exception("Unhandled WebApp error on %s %s", request.method, request.path)
        response = json_error(
            "internal_error",
            "Serverda ichki xatolik yuz berdi. Birozdan so‘ng qayta urining.",
            status=500,
        )

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elapsed_ms = (time.monotonic() - start) * 1000
    if request.path.startswith("/api/") or response.status >= 400:
        logger.info(
            "WEBAPP %s %s -> %s (%.1fms)",
            request.method,
            request.path,
            response.status,
            elapsed_ms,
        )
    return response
