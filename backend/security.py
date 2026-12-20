"""Small, dependency-free API protection: per-IP rate limits and an optional admin key."""
import hmac
import time
from collections import defaultdict, deque
from typing import Deque, Dict

from fastapi import Header, HTTPException, Request

from backend import config

# (bucket name, client ip) -> timestamps of recent requests. Per-process memory,
# which is fine for a single uvicorn worker (the free-tier deployment).
_hits: Dict[tuple, Deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    # Behind Render/Vercel proxies the real client is the first X-Forwarded-For entry.
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(bucket: str, limit_getter, window_s: int = 60):
    """FastAPI dependency factory. `limit_getter` is called per request so env
    changes and tests can adjust the limit without rebuilding the app."""

    def dependency(request: Request):
        if not config.RATE_LIMIT_ENABLED:
            return
        limit = limit_getter()
        now = time.time()
        q = _hits[(bucket, _client_ip(request))]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            retry = max(1, int(window_s - (now - q[0])))
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded ({limit} requests per {window_s}s). Retry in {retry}s.",
                headers={"Retry-After": str(retry)},
            )
        q.append(now)

    return dependency


def require_admin(x_api_key: str = Header(default="")):
    """No-op unless ADMIN_API_KEY is set; then it must match the X-API-Key header."""
    if not config.ADMIN_API_KEY:
        return
    if not hmac.compare_digest(x_api_key.encode(), config.ADMIN_API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Missing or invalid API key.")
