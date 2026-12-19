import logging
import time
from typing import Any, Callable, Optional, Tuple, TypeVar

import httpx
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

from app.collectors.atcoder import AtCoderAPIError, AtCoderRateLimitError, AtCoderUserNotFoundError
from app.collectors.codechef import (
    CodeChefAPIError,
    CodeChefRateLimitError,
    CodeChefUserNotFoundError,
)
from app.collectors.codeforces import CodeforcesAPIError, CodeforcesUserNotFoundError
from app.collectors.leetcode import LeetCodeAPIError, LeetCodeUserNotFoundError
from app.config import SYNC_MAX_RETRIES, SYNC_RETRY_MAX_SECONDS, SYNC_RETRY_MIN_SECONDS

logger = logging.getLogger(__name__)

T = TypeVar("T")

PERMANENT_EXCEPTION_TYPES = (
    CodeforcesUserNotFoundError,
    LeetCodeUserNotFoundError,
    CodeChefUserNotFoundError,
    AtCoderUserNotFoundError,
    ValueError,
    PermissionError,
)

TRANSIENT_EXCEPTION_TYPES = (
    AtCoderRateLimitError,
    CodeChefRateLimitError,
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.NetworkError,
    httpx.ReadError,
    httpx.RemoteProtocolError,
    ConnectionError,
    TimeoutError,
)

_PERMANENT_MSG_MARKERS = (
    "not found",
    "invalid handle",
    "invalid username",
    "invalid atcoder handle",
    "does not exist",
    "unauthorized",
    "forbidden",
    "authentication failed",
    "http 400",
    "http 401",
    "http 403",
    "http 404",
)


def get_retry_after_seconds(exc: BaseException) -> Optional[float]:
    """Extract Retry-After delay in seconds from exception attribute or HTTP response headers."""
    direct = getattr(exc, "retry_after", None)
    if direct is not None:
        try:
            val = float(direct)
            if val >= 0:
                return val
        except (TypeError, ValueError):
            pass

    response = getattr(exc, "response", None)
    if response is not None and hasattr(response, "headers"):
        raw = response.headers.get("Retry-After")
        if raw:
            try:
                val = float(str(raw).strip())
                if val >= 0:
                    return val
            except (TypeError, ValueError):
                pass
    return None


def is_transient_error(exc: BaseException) -> bool:
    """
    Determine whether an exception represents a transient failure eligible for retry.
    Permanent errors (invalid handles, auth failures, 400/401/403/404) return False.
    """
    if isinstance(exc, PERMANENT_EXCEPTION_TYPES):
        return False

    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code if exc.response is not None else 0
        if status_code == 429 or status_code >= 500:
            return True
        if 400 <= status_code < 500:
            return False

    if isinstance(exc, TRANSIENT_EXCEPTION_TYPES):
        return True

    msg_lower = str(exc).lower()
    if any(marker in msg_lower for marker in _PERMANENT_MSG_MARKERS):
        return False

    if isinstance(exc, (CodeforcesAPIError, LeetCodeAPIError, CodeChefAPIError, AtCoderAPIError)):
        return True

    return False


class _ExponentialBackoffWithRetryAfter:
    """Tenacity wait strategy combining exponential back-off with Retry-After header support."""

    def __init__(self, min_wait: float, max_wait: float):
        self.min_wait = max(0.0, float(min_wait))
        self.max_wait = max(self.min_wait, float(max_wait))

    def __call__(self, retry_state: RetryCallState) -> float:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if exc is not None:
            retry_after = get_retry_after_seconds(exc)
            if retry_after is not None:
                return min(max(retry_after, 0.0), self.max_wait)
        attempt = max(1, retry_state.attempt_number)
        delay = self.min_wait * (2 ** (attempt - 1))
        return min(delay, self.max_wait)


def run_with_retry(
    fn: Callable[[], T],
    *,
    platform: str,
    user_id: str,
    max_retries: Optional[int] = None,
    min_wait: Optional[float] = None,
    max_wait: Optional[float] = None,
    sleep_fn: Optional[Callable[[float], Any]] = None,
) -> Tuple[T, int]:
    """
    Execute `fn` with tenacity exponential back-off for transient failures.
    Returns `(result, retry_attempts)` where `retry_attempts` counts how many retries occurred.
    If all attempts fail, attaches `retry_attempts` to the re-raised exception.
    """
    attempts_limit = max(1, int(max_retries if max_retries is not None else SYNC_MAX_RETRIES))
    wait_min = float(min_wait if min_wait is not None else SYNC_RETRY_MIN_SECONDS)
    wait_max = float(max_wait if max_wait is not None else SYNC_RETRY_MAX_SECONDS)
    sleeper = sleep_fn or time.sleep

    retries_performed = 0

    def _before_sleep(retry_state: RetryCallState) -> None:
        nonlocal retries_performed
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        retries_performed = retry_state.attempt_number
        wait_time = retry_state.next_action.sleep if retry_state.next_action else 0.0
        retry_after = get_retry_after_seconds(exc) if exc is not None else None
        extra = f" | Retry-After: {retry_after}s" if retry_after is not None else ""
        logger.warning(
            "[RETRY] Platform: %s | User: %s | Attempt: %d/%d | NextWait: %.2fs%s | Error: %s",
            platform,
            user_id,
            retry_state.attempt_number,
            attempts_limit,
            wait_time,
            extra,
            exc,
        )

    retryer = Retrying(
        stop=stop_after_attempt(attempts_limit),
        wait=_ExponentialBackoffWithRetryAfter(min_wait=wait_min, max_wait=wait_max),
        retry=retry_if_exception(is_transient_error),
        before_sleep=_before_sleep,
        sleep=sleeper,
        reraise=True,
    )

    try:
        result = retryer(fn)
        return result, retries_performed
    except Exception as exc:
        try:
            setattr(exc, "retry_attempts", retries_performed)
        except Exception:
            pass
        if retries_performed > 0:
            logger.error(
                "[RETRY] Platform: %s | User: %s | Exhausted %d/%d attempts | Error: %s",
                platform,
                user_id,
                retries_performed + 1,
                attempts_limit,
                exc,
            )
        raise
