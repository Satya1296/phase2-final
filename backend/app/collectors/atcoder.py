import re
from typing import Any, Dict, List, Optional
import httpx

from app.config import RAW_DATA_DIR, USERS_DATA_DIR
from .base import BaseCollector

ATCODER_SUBMISSIONS_URL = "https://kenkoooo.com/atcoder/atcoder-api/v3/user/submissions"
ATCODER_PAGE_LIMIT = 500
ATCODER_HANDLE_REGEX = re.compile(r"^[A-Za-z0-9_]{1,32}$")


class AtCoderAPIError(Exception):
    """Base exception raised when the AtCoder Problems API fails."""
    pass


class AtCoderUserNotFoundError(AtCoderAPIError):
    """Raised when an AtCoder handle is invalid or rejected by the API."""
    pass


class AtCoderRateLimitError(AtCoderAPIError):
    """Raised when AtCoder Problems API returns HTTP 429."""

    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


def _parse_retry_after(resp: httpx.Response) -> Optional[float]:
    raw = resp.headers.get("Retry-After")
    if not raw:
        return None
    try:
        val = float(raw.strip())
        return val if val >= 0 else None
    except Exception:
        return None


class AtCoderCollector(BaseCollector):
    """
    Collector for retrieving public submission history from the Kenkoooo
    AtCoder Problems API v3 (incremental via `from_second` epoch cursor).
    """

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        return {
            "User-Agent": "CodeRecall-AI-CP-RAG/1.0",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        }

    def validate_handle(self, handle: str) -> str:
        clean = (handle or "").strip()
        if not clean:
            raise AtCoderUserNotFoundError("AtCoder handle cannot be empty.")
        if not ATCODER_HANDLE_REGEX.match(clean):
            raise AtCoderUserNotFoundError(
                f"Invalid AtCoder handle format '{clean}'. Only letters, digits, and underscores are allowed."
            )
        return clean

    def fetch_submissions(
        self,
        handle: str,
        from_second: int = 0,
        max_pages: int = 20,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Incrementally fetch AtCoder submissions starting at `from_second` (Unix epoch seconds).
        The Kenkoooo API returns up to 500 submissions sorted ascending by epoch_second.
        """
        clean_handle = self.validate_handle(handle)
        cursor = max(0, int(from_second or 0))
        all_submissions: List[Dict[str, Any]] = []
        seen_ids = set()

        with httpx.Client(timeout=self.timeout) as client:
            for _ in range(max_pages):
                params = {"user": clean_handle, "from_second": cursor}
                try:
                    resp = client.get(
                        ATCODER_SUBMISSIONS_URL,
                        params=params,
                        headers=self._headers(),
                    )
                except httpx.HTTPError as exc:
                    raise AtCoderAPIError(f"Network error contacting AtCoder API: {exc}") from exc

                if resp.status_code == 429:
                    retry_after = _parse_retry_after(resp)
                    raise AtCoderRateLimitError(
                        "AtCoder Problems API rate-limited this request (HTTP 429).",
                        retry_after=retry_after,
                    )
                if resp.status_code in {400, 404}:
                    raise AtCoderUserNotFoundError(
                        f"AtCoder handle '{clean_handle}' not found or invalid (HTTP {resp.status_code})."
                    )
                if resp.status_code >= 500:
                    raise AtCoderAPIError(f"AtCoder Problems API server error (HTTP {resp.status_code}).")
                if resp.status_code != 200:
                    raise AtCoderAPIError(f"Unexpected HTTP {resp.status_code} from AtCoder API.")

                try:
                    page = resp.json()
                except Exception as exc:
                    raise AtCoderAPIError(f"Invalid JSON returned by AtCoder API: {exc}") from exc

                if not isinstance(page, list):
                    raise AtCoderAPIError("Unexpected payload format from AtCoder API (expected JSON list).")

                if not page:
                    break

                max_epoch = cursor
                added_in_page = 0
                for item in page:
                    sid = item.get("id")
                    if sid is not None and sid not in seen_ids:
                        seen_ids.add(sid)
                        all_submissions.append(item)
                        added_in_page += 1
                    ep = item.get("epoch_second")
                    if isinstance(ep, (int, float)) and int(ep) > max_epoch:
                        max_epoch = int(ep)

                if len(page) < ATCODER_PAGE_LIMIT or (max_epoch == cursor and added_in_page == 0):
                    break
                cursor = max_epoch + 1

        # Compute next cursor from max epoch_second seen
        next_cursor = from_second
        for item in all_submissions:
            ep = item.get("epoch_second")
            if isinstance(ep, (int, float)) and int(ep) > next_cursor:
                next_cursor = int(ep)

        payload = {
            "status": "OK",
            "handle": clean_handle,
            "from_second": from_second,
            "next_cursor": next_cursor,
            "result": all_submissions,
        }

        # Persist raw JSON response locally when non-empty
        if all_submissions:
            if user_id:
                save_path = USERS_DATA_DIR / user_id / "raw" / f"atcoder_{clean_handle.lower()}.json"
            else:
                save_path = RAW_DATA_DIR / "atcoder" / f"{clean_handle.lower()}_submissions.json"
            try:
                self.save_raw_json(payload, save_path)
            except Exception:
                pass

        return payload
