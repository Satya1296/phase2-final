import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SyncHistoryRecord(Base):
    """
    Immutable append-only history log for every automatic and manual platform sync.
    Never overwrites previous execution records.
    """

    __tablename__ = "sync_history"

    id = Column(String, primary_key=True, default=lambda: f"sync_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    platform = Column(String, index=True, nullable=False)  # codeforces, leetcode, codechef, atcoder, github

    started_at = Column(DateTime, default=_utc_now, nullable=False, index=True)
    completed_at = Column(DateTime, nullable=True)
    trigger_type = Column(String, nullable=False, default="manual")  # "automatic" | "manual"

    new_submissions_fetched = Column(Integer, nullable=False, default=0)
    submissions_stored = Column(Integer, nullable=False, default=0)
    submissions_indexed = Column(Integer, nullable=False, default=0)
    duplicates_skipped = Column(Integer, nullable=False, default=0)

    status = Column(String, index=True, nullable=False, default="running")  # running | success | partial | failed
    retry_attempts = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    last_cursor = Column(String, nullable=True)


class PlatformSyncCursor(Base):
    """Independent incremental sync cursor/state per (user_id, platform)."""

    __tablename__ = "platform_sync_cursors"
    __table_args__ = (
        UniqueConstraint("user_id", "platform", name="uq_cursor_user_platform"),
    )

    id = Column(String, primary_key=True, default=lambda: f"cur_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    platform = Column(String, index=True, nullable=False)
    last_cursor = Column(String, nullable=True)  # e.g. epoch_second for AtCoder, ISO timestamp / sub ID for others
    last_synced_at = Column(DateTime, nullable=True)
    last_status = Column(String, nullable=True)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)
