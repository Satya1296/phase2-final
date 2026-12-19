from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class WeakTopicInfo(BaseModel):
    tag: str
    mastery_score: float
    total_attempts: int
    accepted_attempts: int
    failed_attempts: int
    unique_problems: int
    solved_problems: int
    unresolved_problems: int
    accuracy_percent: float
    source: str = "submission_history"


class PracticePlanEligibilityResponse(BaseModel):
    eligible: bool
    total_synced_submissions: int
    minimum_required: int = 50
    remaining_to_unlock: int
    codeforces_connected: bool
    codeforces_handle: Optional[str] = None
    weak_topics_preview: List[WeakTopicInfo] = []
    message: str


class GeneratePracticePlanRequest(BaseModel):
    problems_per_day: int = Field(
        default=3,
        ge=3,
        le=5,
        description="Number of real unsolved problems to schedule per day (3-5).",
    )


class PracticePlanProblemResponse(BaseModel):
    id: str
    day_number: int
    order_in_day: int
    platform: str
    problem_id: str
    contest_id: Optional[int] = None
    problem_index: Optional[str] = None
    problem_name: str
    rating: Optional[int] = None
    tags: List[str] = []
    problem_url: str
    is_weak_topic_match: bool
    matched_weak_topic: Optional[str] = None
    reason: str
    status: str
    completed_at: Optional[datetime] = None
    completed_submission_id: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class PracticePlanDayResponse(BaseModel):
    day_number: int
    date: str
    total_problems: int
    completed_problems: int
    remaining_problems: int
    is_completed: bool
    is_today: bool
    problems: List[PracticePlanProblemResponse] = []


class PracticePlanDetailResponse(BaseModel):
    id: str
    user_id: str
    is_active: bool
    duration_days: int
    problems_per_day: int
    start_date: str
    current_day: int

    user_rating: Optional[int] = None
    estimated_rating: Optional[int] = None
    min_rating: int
    max_rating: int
    difficulty_source: str
    difficulty_fallback: bool
    difficulty_note: Optional[str] = None

    weak_topics: List[WeakTopicInfo] = []
    weak_topic_match_pct: float

    total_problems: int
    completed_problems: int
    remaining_problems: int
    completion_percentage: float
    completed_days: int
    current_streak: int
    longest_streak: int
    last_completed_date: Optional[str] = None

    days: List[PracticePlanDayResponse] = []
    created_at: datetime
    updated_at: datetime


class PracticePlanResponse(BaseModel):
    has_plan: bool
    eligibility: PracticePlanEligibilityResponse
    plan: Optional[PracticePlanDetailResponse] = None


class PracticePlanTodayResponse(BaseModel):
    has_plan: bool
    current_day: Optional[int] = None
    date: Optional[str] = None
    total_problems: int = 0
    completed_problems: int = 0
    remaining_problems: int = 0
    problems: List[PracticePlanProblemResponse] = []
    pending_problems: List[PracticePlanProblemResponse] = []
    completed_list: List[PracticePlanProblemResponse] = []
    message: str


class RefreshProgressResponse(BaseModel):
    newly_completed_count: int
    completed_problem_ids: List[str] = []
    message: str
    plan: Optional[PracticePlanDetailResponse] = None
