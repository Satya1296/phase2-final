from typing import Any, Dict, List, Optional
from pydantic import BaseModel


class ConnectedPlatformItem(BaseModel):
    platform: str
    handle: str


class OverviewAnalyticsResponse(BaseModel):
    username: str
    has_data: bool
    total_submissions: int
    unique_problems_attempted: int
    unique_problems_solved: int
    accepted_submissions: int
    wrong_answers: int
    time_limit_exceeded: int
    runtime_errors: int
    compilation_errors: int
    other_verdicts: int
    acceptance_rate: float
    connected_platforms_count: int
    connected_platforms: List[ConnectedPlatformItem] = []
    codeforces_rating: Optional[int] = None
    codeforces_rank: Optional[str] = None
    codeforces_rating_note: Optional[str] = None


class PlatformStatItem(BaseModel):
    platform: str
    display_name: str
    connected: bool
    handle: Optional[str] = None
    total_submissions: int
    unique_problems_attempted: int
    unique_problems_solved: int
    accepted_submissions: int
    wrong_answers: int
    time_limit_exceeded: int
    runtime_errors: int
    acceptance_rate: float
    platform_rating_label: Optional[str] = None
    platform_rating_value: Optional[str] = None
    most_recent_submission_date: Optional[str] = None
    note: Optional[str] = None


class PlatformsAnalyticsResponse(BaseModel):
    platforms: List[PlatformStatItem] = []
    comparison_note: str


class TopicStatItem(BaseModel):
    topic: str
    unique_problems_solved: int
    unique_problems_attempted: int
    accepted_submissions: int
    total_submissions: int
    failed_submissions: int
    acceptance_rate: float
    raw_tags: List[str] = []


class TopicsAnalyticsResponse(BaseModel):
    topics: List[TopicStatItem] = []
    strongest_topics: List[TopicStatItem] = []
    improvement_topics: List[TopicStatItem] = []
    unclassified_solved: int
    unclassified_attempted: int
    classified_solved_count: int
    has_topic_metadata: bool
    overlap_note: str


class CodeforcesDifficultyBand(BaseModel):
    band: str
    min_rating: Optional[int] = None
    max_rating: Optional[int] = None
    unique_problems_solved: int
    unique_problems_attempted: int


class OtherPlatformDifficultyItem(BaseModel):
    platform: str
    display_name: str
    labels: Dict[str, int] = {}
    unavailable_solved_count: int = 0
    note: str


class DifficultyAnalyticsResponse(BaseModel):
    codeforces_bands: List[CodeforcesDifficultyBand] = []
    codeforces_rated_solved_count: int
    codeforces_unrated_solved_count: int
    codeforces_highest_rating_solved: Optional[int] = None
    codeforces_average_rating_solved: Optional[float] = None
    other_platforms: List[OtherPlatformDifficultyItem] = []
    rating_separation_note: str


class VerdictDistributionItem(BaseModel):
    verdict: str
    label: str
    count: int
    percentage: float


class AcceptedComparison(BaseModel):
    accepted: int
    non_accepted: int
    accepted_percentage: float
    non_accepted_percentage: float


class DailyActivityItem(BaseModel):
    date: str
    total: int
    accepted: int
    unique_solved: int


class WeeklyActivityItem(BaseModel):
    week_label: str
    week_start: str
    total: int
    accepted: int
    unique_solved: int


class MonthlyActivityItem(BaseModel):
    month: str
    label: str
    total: int
    accepted: int
    acceptance_rate: float
    unique_solved: int


class MostActiveDay(BaseModel):
    date: str
    weekday: str
    count: int


class MostActiveWeekday(BaseModel):
    weekday: str
    count: int


class RecentTrend(BaseModel):
    current_month_label: str
    current_month_total: int
    current_month_acceptance_rate: float
    previous_month_label: str
    previous_month_total: int
    previous_month_acceptance_rate: float
    acceptance_rate_delta: float
    direction: str


class ActivityAnalyticsResponse(BaseModel):
    verdict_distribution: List[VerdictDistributionItem] = []
    accepted_vs_non_accepted: AcceptedComparison
    daily_activity: List[DailyActivityItem] = []
    weekly_activity: List[WeeklyActivityItem] = []
    monthly_activity: List[MonthlyActivityItem] = []
    most_active_day: Optional[MostActiveDay] = None
    most_active_weekday: Optional[MostActiveWeekday] = None
    current_streak: int
    longest_streak: int
    current_plan_streak: Optional[int] = None
    longest_plan_streak: Optional[int] = None
    active_days_count: int
    unparsed_timestamps_count: int = 0
    recent_trend: Optional[RecentTrend] = None


class InsightItem(BaseModel):
    category: str
    title: str
    detail: str


class InsightsAnalyticsResponse(BaseModel):
    has_sufficient_data: bool
    insufficient_data_message: Optional[str] = None
    insights: List[InsightItem] = []
    strongest_topics: List[str] = []
    improvement_topics: List[str] = []
    suggestions: List[str] = []


class FullAnalyticsReportResponse(BaseModel):
    generated_at: str
    overview: OverviewAnalyticsResponse
    platforms: PlatformsAnalyticsResponse
    topics: TopicsAnalyticsResponse
    difficulty: DifficultyAnalyticsResponse
    activity: ActivityAnalyticsResponse
    insights: InsightsAnalyticsResponse


class ApproachExampleSubmission(BaseModel):
    submission_id: str
    platform: str
    problem_id: str
    problem_title: str
    problem_url: str
    submission_url: str
    language: str
    confidence: str
    evidence: str


class ApproachBreakdownItem(BaseModel):
    approach: str
    count: int
    percentage: float
    confirmed_count: int
    inferred_count: int
    confidence: str
    examples: List[ApproachExampleSubmission] = []


class AlgorithmApproachItem(BaseModel):
    algorithm: str
    total_unique_solved: int
    analysed_problems_count: int
    missing_code_count: int
    has_sufficient_evidence: bool
    confidence_level: str
    most_used_approach: Optional[str] = None
    most_used_count: int
    most_used_percentage: float
    approaches: List[ApproachBreakdownItem] = []
    other_approaches: List[str] = []
    typical_pattern_steps: List[str] = []
    explanation: str
    example_submissions: List[ApproachExampleSubmission] = []
    suggestion: str
    multi_approach_problems: int = 0


class CodingHabitItem(BaseModel):
    algorithm: str
    observation: str
    evidence: str


class ApproachSuggestionItem(BaseModel):
    algorithm: str
    current_approach: str
    suggestion: str


class ApproachAnalysisSummaryResponse(BaseModel):
    generated_at: str
    total_unique_solved: int
    total_solved_with_source_code: int
    total_solved_without_source_code: int
    has_source_code: bool
    cache_version: int = 0
    algorithms: List[AlgorithmApproachItem] = []
    coding_habits: List[CodingHabitItem] = []
    improvement_suggestions: List[ApproachSuggestionItem] = []
    insufficient_evidence_algorithms: List[str] = []
    notice: str


class ApproachExamplesResponse(BaseModel):
    algorithm: str
    approach: Optional[str] = None
    examples: List[ApproachExampleSubmission] = []
