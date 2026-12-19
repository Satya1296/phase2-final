import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class GitHubSolutionAnalysis(Base):
    """
    Stores precomputed per-file GitHub solution analysis for an authenticated user.
    Unique constraint (user_id, repo_full_name, file_path) guarantees idempotent syncs
    and prevents duplicate counts on repeated syncs.
    """

    __tablename__ = "github_solution_analyses"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "repo_full_name",
            "file_path",
            name="uq_gh_user_repo_path",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: f"gha_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    repo_full_name = Column(String, index=True, nullable=False)
    file_path = Column(String, nullable=False)

    # Stable problem-level key for cross-file deduplication: "{platform}:{normalized_problem_id}"
    problem_key = Column(String, index=True, nullable=False)
    file_sha = Column(String, nullable=True)
    content_hash = Column(String, nullable=True)

    platform = Column(String, nullable=False, default="github")
    problem_id = Column(String, nullable=False)
    problem_title = Column(String, nullable=False)
    problem_url = Column(String, nullable=False)
    linked_submission_id = Column(String, index=True, nullable=True)

    language = Column(String, nullable=False, default="unknown")
    source_code = Column(Text, nullable=True)

    detected_algorithms = Column(JSON, nullable=False, default=list)
    detected_approaches = Column(JSON, nullable=False, default=list)
    primary_approach = Column(String, nullable=True)

    # "analysed" | "skipped" | "pending" | "failed"
    analysis_status = Column(String, index=True, nullable=False, default="pending")
    error_message = Column(Text, nullable=True)

    synced_at = Column(DateTime, default=_utc_now, nullable=False)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)


class GitHubSyncStatus(Base):
    """Tracks live and latest GitHub batch sync progress for each authenticated user."""

    __tablename__ = "github_sync_statuses"

    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    repo_full_name = Column(String, nullable=False, default="")
    state = Column(String, nullable=False, default="idle")  # "idle" | "syncing" | "completed" | "failed"

    files_discovered = Column(Integer, nullable=False, default=0)
    files_analysed = Column(Integer, nullable=False, default=0)
    files_updated = Column(Integer, nullable=False, default=0)
    files_skipped = Column(Integer, nullable=False, default=0)
    files_failed = Column(Integer, nullable=False, default=0)
    unique_problems_count = Column(Integer, nullable=False, default=0)

    progress_percent = Column(Float, nullable=False, default=0.0)
    current_file = Column(String, nullable=True)
    message = Column(Text, nullable=True)

    last_synced_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)


class UserAlgorithmStats(Base):
    """
    Precomputed per-user, per-algorithm dashboard & approach counts.
    Updated ONLY during sync/upload recalculation, NEVER when viewing a question.
    """

    __tablename__ = "user_algorithm_stats"
    __table_args__ = (
        UniqueConstraint("user_id", "algorithm", name="uq_user_algo_stat"),
    )

    id = Column(String, primary_key=True, default=lambda: f"uas_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    algorithm = Column(String, index=True, nullable=False)

    unique_solutions_count = Column(Integer, nullable=False, default=0)
    github_solutions_count = Column(Integer, nullable=False, default=0)
    submission_solved_count = Column(Integer, nullable=False, default=0)

    most_used_approach = Column(String, nullable=True)
    most_used_count = Column(Integer, nullable=False, default=0)
    most_used_percentage = Column(Float, nullable=False, default=0.0)
    approaches_breakdown = Column(JSON, nullable=False, default=list)
    confidence_level = Column(String, nullable=False, default="insufficient")
    example_problems = Column(JSON, nullable=False, default=list)

    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)
