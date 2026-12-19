import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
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
from sqlalchemy.orm import relationship

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PracticePlan(Base):
    """Stores a user's personalized 14-day competitive programming practice plan."""

    __tablename__ = "practice_plans"

    id = Column(String, primary_key=True, default=lambda: f"plan_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)
    is_active = Column(Boolean, default=True, index=True, nullable=False)

    duration_days = Column(Integer, default=14, nullable=False)
    problems_per_day = Column(Integer, default=3, nullable=False)
    start_date = Column(String, nullable=False)  # YYYY-MM-DD (UTC)

    # Difficulty / rating targeting metadata
    user_rating = Column(Integer, nullable=True)
    estimated_rating = Column(Integer, nullable=True)
    min_rating = Column(Integer, nullable=False)
    max_rating = Column(Integer, nullable=False)
    difficulty_source = Column(String, nullable=False, default="codeforces_rating")
    difficulty_fallback = Column(Boolean, default=False, nullable=False)
    difficulty_note = Column(Text, nullable=True)

    # Weak topic analysis snapshot
    weak_topics = Column(JSON, nullable=False, default=list)
    weak_topic_match_pct = Column(Float, default=0.0, nullable=False)

    # Progress & streak summary (recomputed idempotently from completions)
    total_problems = Column(Integer, default=0, nullable=False)
    completed_problems = Column(Integer, default=0, nullable=False)
    completion_percentage = Column(Float, default=0.0, nullable=False)
    current_streak = Column(Integer, default=0, nullable=False)
    longest_streak = Column(Integer, default=0, nullable=False)
    last_completed_date = Column(String, nullable=True)  # YYYY-MM-DD (UTC)

    created_at = Column(DateTime, default=_utc_now, nullable=False)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)

    problems = relationship(
        "PracticePlanProblem",
        back_populates="plan",
        cascade="all, delete-orphan",
        order_by="PracticePlanProblem.day_number, PracticePlanProblem.order_in_day",
    )
    completions = relationship(
        "PracticePlanCompletion",
        back_populates="plan",
        cascade="all, delete-orphan",
    )


class PracticePlanProblem(Base):
    """Stores an individual recommended problem assigned to a day in a practice plan."""

    __tablename__ = "practice_plan_problems"
    __table_args__ = (
        UniqueConstraint("plan_id", "platform", "problem_id", name="uq_plan_platform_problem"),
    )

    id = Column(String, primary_key=True, default=lambda: f"pp_{uuid.uuid4().hex[:12]}")
    plan_id = Column(String, ForeignKey("practice_plans.id"), index=True, nullable=False)
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)

    day_number = Column(Integer, index=True, nullable=False)  # 1..14
    order_in_day = Column(Integer, nullable=False, default=1)  # 1..5

    platform = Column(String, nullable=False, default="codeforces")
    problem_id = Column(String, nullable=False)  # e.g., "1900B"
    contest_id = Column(Integer, nullable=True)
    problem_index = Column(String, nullable=True)
    problem_name = Column(String, nullable=False)
    rating = Column(Integer, nullable=True)
    tags = Column(JSON, nullable=False, default=list)
    problem_url = Column(String, nullable=False)

    is_weak_topic_match = Column(Boolean, default=False, nullable=False)
    matched_weak_topic = Column(String, nullable=True)
    reason = Column(Text, nullable=False)

    status = Column(String, nullable=False, default="pending")  # "pending" | "completed"
    completed_at = Column(DateTime, nullable=True)
    completed_submission_id = Column(String, nullable=True)

    plan = relationship("PracticePlan", back_populates="problems")
    completion = relationship(
        "PracticePlanCompletion",
        back_populates="plan_problem",
        uselist=False,
        cascade="all, delete-orphan",
    )


class PracticePlanCompletion(Base):
    """
    Immutable completion event linking an accepted submission to a planned problem.
    Unique constraints guarantee repeated syncs cannot create duplicate completions.
    """

    __tablename__ = "practice_plan_completions"
    __table_args__ = (
        UniqueConstraint("plan_problem_id", name="uq_completion_plan_problem"),
        UniqueConstraint("plan_id", "platform", "problem_id", name="uq_completion_plan_platform_problem"),
    )

    id = Column(String, primary_key=True, default=lambda: f"ppc_{uuid.uuid4().hex[:12]}")
    plan_id = Column(String, ForeignKey("practice_plans.id"), index=True, nullable=False)
    plan_problem_id = Column(String, ForeignKey("practice_plan_problems.id"), index=True, nullable=False)
    user_id = Column(String, ForeignKey("users.id"), index=True, nullable=False)

    platform = Column(String, nullable=False)
    problem_id = Column(String, nullable=False)
    submission_id = Column(String, nullable=False)
    completed_date = Column(String, index=True, nullable=False)  # YYYY-MM-DD (UTC)
    completed_at = Column(DateTime, default=_utc_now, nullable=False)

    plan = relationship("PracticePlan", back_populates="completions")
    plan_problem = relationship("PracticePlanProblem", back_populates="completion")
