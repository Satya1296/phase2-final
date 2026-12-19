import logging
from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded

from app.auth.jwt import decode_access_token
from app.config import (
    RATE_LIMIT_ENABLED,
    RATE_LIMIT_STORAGE_URI,
    TRUSTED_PROXY_IPS,
)

logger = logging.getLogger(__name__)


def get_client_ip(request: Request) -> str:
    """
    Determine client IP safely without blindly trusting arbitrary X-Forwarded-For headers.
    X-Forwarded-For is honored ONLY when the immediate peer IP is listed in TRUSTED_PROXY_IPS.
    """
    direct_host = request.client.host if (request.client and request.client.host) else "unknown"
    if TRUSTED_PROXY_IPS and direct_host in TRUSTED_PROXY_IPS:
        xff = request.headers.get("X-Forwarded-For")
        if xff:
            # First IP in the chain is the original client
            candidate = xff.split(",")[0].strip()
            if candidate:
                return candidate
    return direct_host


def get_chat_rate_limit_key(request: Request) -> str:
    """
    Identify chat callers by authenticated user ID (verified Bearer JWT `sub`)
    so distinct users never share a rate-limit bucket behind the same IP.
    Falls back to client IP only when unauthenticated.
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        payload = decode_access_token(token)
        if payload and payload.get("sub"):
            return f"user:{payload['sub']}"
    return f"ip:{get_client_ip(request)}"


# NOTE: Default `RATE_LIMIT_STORAGE_URI=memory://` is intended for single-worker local development.
# For multi-worker production deployments, configure a shared backend such as Redis:
#   RATE_LIMIT_STORAGE_URI=redis://localhost:6379/0
limiter = Limiter(
    key_func=get_client_ip,
    storage_uri=RATE_LIMIT_STORAGE_URI,
    enabled=RATE_LIMIT_ENABLED,
    headers_enabled=True,
)


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Return a clean, non-sensitive HTTP 429 response with Retry-After header when available."""
    retry_after = None
    headers = {}
    try:
        # slowapi attaches view_rate_limit headers via limiter._inject_headers if present
        detail_str = str(getattr(exc, "detail", "") or "")
        logger.warning(
            "[RATE-LIMIT] Exceeded on %s %s | Limit: %s",
            request.method,
            request.url.path,
            detail_str,
        )
        # Preserve slowapi rate limit headers if available on request.state
        response = JSONResponse(
            status_code=429,
            content={
                "detail": "Rate limit exceeded. Please wait before trying again.",
            },
            headers=headers,
        )
        current_limit = getattr(request.state, "view_rate_limit", None)
        if current_limit is not None:
            response = request.app.state.limiter._inject_headers(response, current_limit)
        if retry_after is not None and "Retry-After" not in response.headers:
            response.headers["Retry-After"] = str(retry_after)
        return response
    except Exception:
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded. Please wait before trying again."},
        )
