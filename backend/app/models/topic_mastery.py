import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class UserTopicMastery(Base):
    """
    Stores the personalized R2 Topic Mastery score (0-100) and its 4 normalized
    factor scores per (user_id, tag). Recomputed on platform syncs and GitHub syncs.
    """

    __tablename__ = "user_topic_masteries"
    __table_args__ = (
        UniqueConstraint("user_id", "tag", name="uq_user_topic_mastery"),
    )

    id = Column(String, primary_key=True, default=lambda: f"tm_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    tag = Column(String, index=True, nullable=False)
    display_name = Column(String, nullable=False)

    mastery_score = Column(Float, nullable=False, default=0.0)
    mastery_level = Column(String, nullable=False, default="Beginner")  # Beginner/Developing/Good/Strong

    # Four normalized factor scores (each 0-100 before weighting)
    acceptance_score = Column(Float, nullable=False, default=0.0)          # weight 0.35
    attempts_efficiency_score = Column(Float, nullable=False, default=0.0) # weight 0.25
    difficulty_score = Column(Float, nullable=False, default=50.0)         # weight 0.20
    difficulty_available = Column(Boolean, nullable=False, default=False)
    difficulty_note = Column(Text, nullable=True)
    recency_score = Column(Float, nullable=False, default=0.0)             # weight 0.20

    # Evidence counts (strictly separating platform submissions from GitHub-only solutions)
    unique_problems = Column(Integer, nullable=False, default=0)
    accepted_problems = Column(Integer, nullable=False, default=0)
    unresolved_problems = Column(Integer, nullable=False, default=0)
    total_attempts = Column(Integer, nullable=False, default=0)
    accepted_attempts = Column(Integer, nullable=False, default=0)
    failed_attempts = Column(Integer, nullable=False, default=0)
    avg_attempts_before_ac = Column(Float, nullable=True)
    github_only_solutions = Column(Integer, nullable=False, default=0)

    confidence_level = Column(String, nullable=False, default="Low")  # High/Medium/Low
    last_activity_date = Column(String, nullable=True)                # YYYY-MM-DD (UTC)
    explanation = Column(Text, nullable=False, default="")
    formula_version = Column(String, nullable=False, default="r2-v1.0")

    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)


class TopicMasterySnapshot(Base):
    """Stores historical Topic Mastery score snapshots to visualize changes over time."""

    __tablename__ = "topic_mastery_snapshots"
    __table_args__ = (
        UniqueConstraint("user_id", "tag", "snapshot_date", name="uq_tm_snapshot_day"),
    )

    id = Column(String, primary_key=True, default=lambda: f"tms_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    tag = Column(String, index=True, nullable=False)
    snapshot_date = Column(String, index=True, nullable=False)  # YYYY-MM-DD (UTC)
    mastery_score = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime, default=_utc_now, nullable=False)
