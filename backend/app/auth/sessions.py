import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app.auth.jwt import generate_refresh_token, hash_refresh_token
from app.config import REFRESH_TOKEN_EXPIRE_DAYS
from app.models.security import RefreshTokenSession

logger = logging.getLogger(__name__)


class RefreshTokenError(Exception):
    """Raised when a refresh token is missing, invalid, or expired."""
    pass


class RefreshTokenReuseError(RefreshTokenError):
    """Raised when a previously revoked/rotated refresh token is reused."""
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def issue_refresh_session(
    db: Session,
    user_id: str,
    *,
    device_info: Optional[str] = None,
    family_id: Optional[str] = None,
) -> Tuple[str, RefreshTokenSession]:
    """
    Create and persist a new hashed refresh-token session row.
    Returns `(raw_refresh_token, session_record)`. Raw token is NEVER stored or logged.
    """
    raw_token, token_hash = generate_refresh_token()
    now = _utc_now()
    expires_at = now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    fam = family_id or f"fam_{uuid.uuid4().hex[:16]}"
    safe_device = (device_info or "")[:250] or None

    session_rec = RefreshTokenSession(
        user_id=user_id,
        token_family_id=fam,
        token_hash=token_hash,
        device_info=safe_device,
        created_at=now,
        expires_at=expires_at,
    )
    db.add(session_rec)
    db.commit()
    db.refresh(session_rec)
    return raw_token, session_rec


def rotate_refresh_session(
    db: Session,
    raw_token: str,
    *,
    device_info: Optional[str] = None,
) -> Tuple[str, str, RefreshTokenSession]:
    """
    Validate and rotate a refresh token:
    - Unknown or expired token -> RefreshTokenError
    - Already revoked token -> REUSE DETECTED! Revokes the entire token family and raises RefreshTokenReuseError
    - Valid active token -> Marks old row revoked (reason='rotated'), issues new token in same family
    Returns `(user_id, new_raw_token, new_session_record)`.
    """
    if not raw_token or not isinstance(raw_token, str):
        raise RefreshTokenError("Refresh token is missing.")

    token_hash = hash_refresh_token(raw_token.strip())
    rec = (
        db.query(RefreshTokenSession)
        .filter(RefreshTokenSession.token_hash == token_hash)
        .first()
    )
    if rec is None:
        raise RefreshTokenError("Invalid refresh token.")

    now = _utc_now()

    if rec.revoked_at is not None:
        # Token reuse detected: revoke every active token in this family immediately
        family_rows = (
            db.query(RefreshTokenSession)
            .filter(
                RefreshTokenSession.token_family_id == rec.token_family_id,
                RefreshTokenSession.revoked_at.is_(None),
            )
            .all()
        )
        for row in family_rows:
            row.revoked_at = now
            row.revoked_reason = "reuse_detected"
        db.commit()
        logger.warning(
            "[AUTH-SECURITY] Refresh token reuse detected; revoked %d active session(s) in family=%s for user_id=%s",
            len(family_rows),
            rec.token_family_id,
            rec.user_id,
        )
        raise RefreshTokenReuseError("Refresh token has been revoked. Please sign in again.")

    exp = _as_utc(rec.expires_at)
    if exp is None or exp <= now:
        rec.revoked_at = now
        rec.revoked_reason = "expired"
        db.commit()
        raise RefreshTokenError("Refresh token expired. Please sign in again.")

    # Issue replacement in same family and invalidate previous token
    new_raw_token, new_hash = generate_refresh_token()
    new_expires = now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    safe_device = (device_info or rec.device_info or "")[:250] or None

    new_rec = RefreshTokenSession(
        user_id=rec.user_id,
        token_family_id=rec.token_family_id,
        token_hash=new_hash,
        device_info=safe_device,
        created_at=now,
        expires_at=new_expires,
    )
    db.add(new_rec)
    db.flush()

    rec.revoked_at = now
    rec.revoked_reason = "rotated"
    rec.replaced_by_id = new_rec.id
    db.commit()
    db.refresh(new_rec)

    return rec.user_id, new_raw_token, new_rec


def revoke_refresh_session(
    db: Session,
    raw_token: str,
    *,
    reason: str = "logout",
) -> bool:
    """Revoke the session matching `raw_token` (idempotent)."""
    if not raw_token or not isinstance(raw_token, str):
        return False
    token_hash = hash_refresh_token(raw_token.strip())
    rec = (
        db.query(RefreshTokenSession)
        .filter(RefreshTokenSession.token_hash == token_hash)
        .first()
    )
    if rec is None:
        return False
    if rec.revoked_at is None:
        rec.revoked_at = _utc_now()
        rec.revoked_reason = reason
        db.commit()
    return True


def revoke_all_user_sessions(
    db: Session,
    user_id: str,
    *,
    reason: str = "account_deleted",
) -> int:
    """Revoke every active refresh session belonging to `user_id`."""
    now = _utc_now()
    rows = (
        db.query(RefreshTokenSession)
        .filter(
            RefreshTokenSession.user_id == user_id,
            RefreshTokenSession.revoked_at.is_(None),
        )
        .all()
    )
    for row in rows:
        row.revoked_at = now
        row.revoked_reason = reason
    if rows:
        db.commit()
    return len(rows)
