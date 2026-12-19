import uuid
from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RefreshTokenSession(Base):
    """
    Stores hashed refresh tokens with rotation family tracking and revocation metadata.
    Raw refresh tokens are NEVER persisted to the database.
    """

    __tablename__ = "refresh_token_sessions"

    id = Column(String, primary_key=True, default=lambda: f"rts_{uuid.uuid4().hex[:16]}")
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    token_family_id = Column(String, index=True, nullable=False)
    token_hash = Column(String(64), unique=True, index=True, nullable=False)  # SHA-256 hex digest
    device_info = Column(String(255), nullable=True)

    created_at = Column(DateTime, default=_utc_now, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    revoked_at = Column(DateTime, nullable=True)
    revoked_reason = Column(String(64), nullable=True)  # rotated | logout | reuse_detected | account_deleted
    replaced_by_id = Column(String, nullable=True)


class AccountDeletionCleanup(Base):
    """
    Tracks asynchronous / retryable cleanup state (ChromaDB vectors & user disk directory)
    after a user account row has been deleted from SQLite so orphaned vectors are never silently ignored.
    """

    __tablename__ = "account_deletion_cleanups"

    id = Column(String, primary_key=True, default=lambda: f"del_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, index=True, nullable=False)  # intentionally no FK: user row is deleted
    status = Column(String(32), index=True, nullable=False, default="pending")  # pending | completed | failed
    chroma_cleanup_done = Column(Boolean, nullable=False, default=False)
    files_cleanup_done = Column(Boolean, nullable=False, default=False)
    vectors_deleted = Column(Integer, nullable=False, default=0)
    retry_count = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)

    created_at = Column(DateTime, default=_utc_now, nullable=False)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)
    completed_at = Column(DateTime, nullable=True)
