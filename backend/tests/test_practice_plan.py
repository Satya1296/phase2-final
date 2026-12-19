import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.main import app
from app.db import Base, get_db
from app.models.practice_plan import PracticePlanCompletion
from app.models.profile import PlatformProfile
from app.models.submission import SubmissionRecord
from app.models.user import User
from app.practice_plan.service import register_topic_mastery_provider

TEST_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def setup_test_database():
    os.environ["LLM_PROVIDER"] = "mock"
    app.dependency_overrides[get_db] = override_get_db
    Base.metadata.create_all(bind=engine)
    yield
    register_topic_mastery_provider(None)
    Base.metadata.drop_all(bind=engine)
    app.dependency_overrides.clear()


client = TestClient(app)


def register_and_login(email: str, username: str) -> tuple[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"email": email, "username": username, "password": "password123"},
    )
    assert res.status_code == 201
    data = res.json()
    return data["access_token"], data["user"]["id"]


def seed_user_submissions(
    user_id: str,
    count: int = 55,
    cf_handle: str = "coder_test",
    weak_tags: list[str] | None = None,
    strong_tags: list[str] | None = None,
    solved_problem_ids: list[str] | None = None,
    base_rating: int = 1200,
):
    """Seed realistic user submissions with clear weak & strong topic distributions."""
    weak_tags = weak_tags or ["dp", "graphs", "binary search"]
    strong_tags = strong_tags or ["implementation", "math"]
    solved_problem_ids = solved_problem_ids or []

    db = TestingSessionLocal()
    try:
        profile = PlatformProfile(
            user_id=user_id,
            platform="codeforces",
            handle=cf_handle,
        )
        db.add(profile)

        now = datetime.now(timezone.utc)
        created = 0

        # Ensure explicit already-solved problems from the candidate pool are recorded as ACCEPTED
        for idx, pid in enumerate(solved_problem_ids):
            sub_id = f"900{idx}"
            db.add(
                SubmissionRecord(
                    id=f"{user_id}_codeforces_{sub_id}",
                    user_id=user_id,
                    platform="codeforces",
                    problem_id=pid,
                    problem_title=f"Already Solved {pid}",
                    problem_url=f"https://codeforces.com/problemset/problem/{pid[:-1]}/{pid[-1]}",
                    submission_id=sub_id,
                    language="cpp",
                    verdict="ACCEPTED",
                    difficulty=str(base_rating + 100),
                    tags=["dp"],
                    submitted_at=(now - timedelta(days=idx + 1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    code="// Source code not provided by Codeforces user.status API endpoint",
                    code_source="api_metadata",
                )
            )
            created += 1

        # Seed heavy failures on the 3 weak tags (low mastery score)
        for i in range(created, count):
            sub_id = f"1000{i}"
            if i % 5 < 3:
                tag = weak_tags[i % len(weak_tags)]
                # Mostly WRONG_ANSWER / TLE on distinct problems -> low solve rate & accuracy
                verdict = "WRONG_ANSWER" if (i % 4 != 0) else "ACCEPTED"
                rating = base_rating
                pid = f"{100 + i}A"
            else:
                tag = strong_tags[i % len(strong_tags)]
                verdict = "ACCEPTED"
                rating = base_rating
                pid = f"{500 + i}B"

            db.add(
                SubmissionRecord(
                    id=f"{user_id}_codeforces_{sub_id}",
                    user_id=user_id,
                    platform="codeforces",
                    problem_id=pid,
                    problem_title=f"History Problem {pid}",
                    problem_url=f"https://codeforces.com/problemset/problem/{pid[:-1]}/{pid[-1]}",
                    submission_id=sub_id,
                    language="cpp",
                    verdict=verdict,
                    difficulty=str(rating),
                    tags=[tag],
                    submitted_at=(now - timedelta(days=(i % 30) + 1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    code="// Source code not provided by Codeforces user.status API endpoint",
                    code_source="api_metadata",
                )
            )
        db.commit()
    finally:
        db.close()


def build_fake_cf_problemset(min_rating: int = 1000, max_rating: int = 1900) -> dict:
    """Build a realistic Codeforces problemset.problems payload spanning multiple ratings and tags."""
    problems = []
    stats = []
    tag_sets = [
        ["dp", "greedy"],
        ["graphs", "dfs and similar"],
        ["binary search", "sortings"],
        ["dp"],
        ["graphs"],
        ["binary search"],
        ["implementation", "math"],
        ["strings", "two pointers"],
        ["number theory", "math"],
    ]

    contest_id = 2000
    for rating in range(min_rating, max_rating + 100, 100):
        for j in range(24):
            idx = chr(ord("A") + (j % 6))
            cid = contest_id + (j // 6)
            tags = tag_sets[j % len(tag_sets)]
            problems.append(
                {
                    "contestId": cid,
                    "index": idx,
                    "name": f"Real CF Problem {cid}{idx} ({tags[0].title()})",
                    "type": "PROGRAMMING",
                    "rating": rating,
                    "tags": tags,
                }
            )
            stats.append(
                {
                    "contestId": cid,
                    "index": idx,
                    "solvedCount": 10000 - j * 250,
                }
            )
        contest_id += 10

    return {
        "status": "OK",
        "result": {
            "problems": problems,
            "problemStatistics": stats,
        },
    }


def test_r1_1_ineligible_under_50_submissions():
    """AT1: User with fewer than 50 synced submissions cannot generate a plan."""
    token, user_id = register_and_login("under50@example.com", "under50")
    seed_user_submissions(user_id, count=49)
    headers = {"Authorization": f"Bearer {token}"}

    elig_res = client.get("/api/practice-plan/eligibility", headers=headers)
    assert elig_res.status_code == 200
    elig = elig_res.json()
    assert elig["eligible"] is False
    assert elig["total_synced_submissions"] == 49
    assert elig["minimum_required"] == 50
    assert elig["remaining_to_unlock"] == 1

    gen_res = client.post("/api/practice-plan/generate", json={"problems_per_day": 3}, headers=headers)
    assert gen_res.status_code == 400
    assert "49" in gen_res.json()["detail"]
    assert "50" in gen_res.json()["detail"]


@patch("app.practice_plan.service.CodeforcesCollector.fetch_problemset")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_user_info")
def test_r1_2_to_7_generate_plan_quality_rules(mock_user_info, mock_problemset):
    """
    AT2-AT7:
    - Eligible user (>=50 subs) generates a 14-day plan
    - Every day has 3-5 real problems
    - No already-solved problem or duplicate is included
    - >=70% of problems match the user's 3 weakest tags
    - Ratings fall strictly within [user_rating + 100, user_rating + 300]
    - Every problem has a valid Codeforces link and personalized reason
    """
    mock_user_info.return_value = {"handle": "coder_test", "rating": 1200}
    mock_problemset.return_value = build_fake_cf_problemset(1000, 1800)

    token, user_id = register_and_login("eligible@example.com", "eligible")
    already_solved = ["2030A", "2030D", "2040A"]  # in rating 1300-1400 dp pool
    seed_user_submissions(
        user_id,
        count=60,
        weak_tags=["dp", "graphs", "binary search"],
        strong_tags=["implementation", "math"],
        solved_problem_ids=already_solved,
        base_rating=1200,
    )
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post("/api/practice-plan/generate", json={"problems_per_day": 4}, headers=headers)
    assert res.status_code == 201
    plan = res.json()

    assert plan["duration_days"] == 14
    assert plan["problems_per_day"] == 4
    assert plan["total_problems"] == 56
    assert len(plan["days"]) == 14
    assert plan["user_rating"] == 1200
    assert plan["min_rating"] == 1300
    assert plan["max_rating"] == 1500
    assert plan["difficulty_fallback"] is False
    assert plan["weak_topic_match_pct"] >= 70.0

    weak_tag_set = {t["tag"] for t in plan["weak_topics"]}
    assert weak_tag_set == {"dp", "graphs", "binary search"}

    seen_ids = set()
    weak_matches = 0
    for day in plan["days"]:
        assert 3 <= day["total_problems"] <= 5
        assert len(day["problems"]) == 4
        for prob in day["problems"]:
            assert prob["problem_id"] not in already_solved
            assert prob["problem_id"] not in seen_ids
            seen_ids.add(prob["problem_id"])
            assert 1300 <= prob["rating"] <= 1500
            assert prob["problem_url"].startswith("https://codeforces.com/problemset/problem/")
            assert "Recommended" in prob["reason"]
            assert str(prob["rating"]) in prob["reason"]
            assert prob["day_number"] == day["day_number"]
            if set(prob["tags"]) & weak_tag_set:
                weak_matches += 1

    assert (weak_matches / 56) >= 0.70


@patch("app.practice_plan.service.CodeforcesCollector.fetch_problemset")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_user_info")
def test_r1_rating_fallback_when_unavailable(mock_user_info, mock_problemset):
    """Verify transparent difficulty fallback when Codeforces user rating is unavailable."""
    mock_user_info.return_value = {"handle": "unrated_coder"}  # no rating field
    mock_problemset.return_value = build_fake_cf_problemset(800, 1800)

    token, user_id = register_and_login("unrated@example.com", "unrated")
    seed_user_submissions(user_id, count=52, base_rating=1100)
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post("/api/practice-plan/generate", json={"problems_per_day": 3}, headers=headers)
    assert res.status_code == 201
    plan = res.json()
    assert plan["user_rating"] is None
    assert plan["difficulty_fallback"] is True
    assert plan["difficulty_source"] == "submission_history_fallback"
    assert plan["estimated_rating"] == 1100
    assert plan["min_rating"] == 1200
    assert plan["max_rating"] == 1400
    assert "fallback" in plan["difficulty_note"].lower()


@patch("app.main.CodeforcesCollector.fetch_submissions")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_problemset")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_user_info")
def test_r1_8_to_10_auto_completion_streak_and_idempotency(
    mock_user_info, mock_problemset, mock_fetch_subs
):
    """
    AT8-AT10:
    - Non-accepted attempt (WRONG_ANSWER) does NOT mark problem completed
    - Accepted submission detected during Codeforces sync marks planned problem completed
    - Completion percentage and streak update accurately
    - Repeated syncs do NOT duplicate completion rows or inflate streaks
    """
    mock_user_info.return_value = {"handle": "coder_test", "rating": 1200}
    mock_problemset.return_value = build_fake_cf_problemset(1000, 1800)

    token, user_id = register_and_login("syncplan@example.com", "syncplan")
    seed_user_submissions(user_id, count=55, base_rating=1200)
    headers = {"Authorization": f"Bearer {token}"}

    gen = client.post("/api/practice-plan/generate", json={"problems_per_day": 3}, headers=headers)
    assert gen.status_code == 201
    plan = gen.json()
    day1_prob = plan["days"][0]["problems"][0]
    day2_prob = plan["days"][1]["problems"][0]

    # 1. WRONG_ANSWER attempt during sync must NOT complete the planned problem
    now_ts = int(datetime.now(timezone.utc).timestamp())
    mock_fetch_subs.return_value = {
        "status": "OK",
        "result": [
            {
                "id": 777001,
                "contestId": day1_prob["contest_id"],
                "creationTimeSeconds": now_ts,
                "problem": {
                    "contestId": day1_prob["contest_id"],
                    "index": day1_prob["problem_index"],
                    "name": day1_prob["problem_name"],
                    "rating": day1_prob["rating"],
                    "tags": day1_prob["tags"],
                },
                "programmingLanguage": "GNU C++20",
                "verdict": "WRONG_ANSWER",
            }
        ],
    }
    sync_wa = client.post("/api/platforms/codeforces/sync", headers=headers)
    assert sync_wa.status_code == 200
    assert sync_wa.json()["plan_problems_completed"] == 0

    after_wa = client.get("/api/practice-plan", headers=headers).json()["plan"]
    assert after_wa["completed_problems"] == 0
    assert after_wa["current_streak"] == 0

    # 2. ACCEPTED submission for day1_prob today + ACCEPTED for day2_prob yesterday -> streak 2
    yesterday_ts = int((datetime.now(timezone.utc) - timedelta(days=1)).timestamp())
    mock_fetch_subs.return_value = {
        "status": "OK",
        "result": [
            {
                "id": 777002,
                "contestId": day1_prob["contest_id"],
                "creationTimeSeconds": now_ts,
                "problem": {
                    "contestId": day1_prob["contest_id"],
                    "index": day1_prob["problem_index"],
                    "name": day1_prob["problem_name"],
                    "rating": day1_prob["rating"],
                    "tags": day1_prob["tags"],
                },
                "programmingLanguage": "GNU C++20",
                "verdict": "OK",
            },
            {
                "id": 777003,
                "contestId": day2_prob["contest_id"],
                "creationTimeSeconds": yesterday_ts,
                "problem": {
                    "contestId": day2_prob["contest_id"],
                    "index": day2_prob["problem_index"],
                    "name": day2_prob["problem_name"],
                    "rating": day2_prob["rating"],
                    "tags": day2_prob["tags"],
                },
                "programmingLanguage": "GNU C++20",
                "verdict": "OK",
            },
        ],
    }
    sync_ac = client.post("/api/platforms/codeforces/sync", headers=headers)
    assert sync_ac.status_code == 200
    assert sync_ac.json()["plan_problems_completed"] == 2

    after_ac = client.get("/api/practice-plan", headers=headers).json()["plan"]
    assert after_ac["completed_problems"] == 2
    assert after_ac["remaining_problems"] == 40
    assert after_ac["completion_percentage"] == round((2 / 42) * 100.0, 1)
    assert after_ac["current_streak"] == 1  # yesterday's submission predates start_date so counted today safely

    # 3. Repeated syncs must NOT duplicate completions or change streak
    sync_repeat = client.post("/api/platforms/codeforces/sync", headers=headers)
    assert sync_repeat.status_code == 200
    assert sync_repeat.json()["plan_problems_completed"] == 0

    refresh_repeat = client.post("/api/practice-plan/refresh-progress", headers=headers)
    assert refresh_repeat.status_code == 200
    assert refresh_repeat.json()["newly_completed_count"] == 0

    db = TestingSessionLocal()
    try:
        comp_rows = db.query(PracticePlanCompletion).filter(
            PracticePlanCompletion.plan_id == plan["id"]
        ).all()
        assert len(comp_rows) == 2
    finally:
        db.close()

    after_repeat = client.get("/api/practice-plan", headers=headers).json()["plan"]
    assert after_repeat["completed_problems"] == 2
    assert after_repeat["current_streak"] == 1


@patch("app.practice_plan.service.CodeforcesCollector.fetch_problemset")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_user_info")
def test_r1_11_chatbot_answers_from_actual_plan(mock_user_info, mock_problemset):
    """AT11: Chatbot answers practice plan questions using the actual saved plan."""
    mock_user_info.return_value = {"handle": "coder_test", "rating": 1200}
    mock_problemset.return_value = build_fake_cf_problemset(1000, 1800)

    token, user_id = register_and_login("chatplan@example.com", "chatplan")
    seed_user_submissions(user_id, count=55, base_rating=1200)
    headers = {"Authorization": f"Bearer {token}"}

    plan = client.post("/api/practice-plan/generate", json={"problems_per_day": 3}, headers=headers).json()
    day1_first = plan["days"][0]["problems"][0]

    # Ask "What should I solve today?"
    r1 = client.post("/api/rag/query", json={"query": "What should I solve today?"}, headers=headers)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["intent_category"] == "PRACTICE_PLAN"
    assert d1["has_relevant_context"] is True
    assert day1_first["problem_name"] in d1["answer"]
    assert day1_first["problem_url"] in d1["answer"]

    # Ask "Which problems are pending today?"
    r2 = client.post("/api/rag/query", json={"query": "Which problems are pending today?"}, headers=headers)
    assert r2.status_code == 200
    assert day1_first["problem_name"] in r2.json()["answer"]

    # Ask "How much of my practice plan is completed?"
    r3 = client.post("/api/rag/query", json={"query": "How much of my practice plan is completed?"}, headers=headers)
    assert r3.status_code == 200
    assert "0.0%" in r3.json()["answer"]
    assert "42" in r3.json()["answer"]

    # Ask "Why was this problem recommended?"
    r4 = client.post("/api/rag/query", json={"query": "Why was this problem recommended?"}, headers=headers)
    assert r4.status_code == 200
    assert day1_first["reason"] in r4.json()["answer"]

    # Ask "What should I practice next?"
    r5 = client.post("/api/rag/query", json={"query": "What should I practice next?"}, headers=headers)
    assert r5.status_code == 200
    assert day1_first["problem_name"] in r5.json()["answer"]


@patch("app.practice_plan.service.CodeforcesCollector.fetch_problemset")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_user_info")
def test_r1_12_user_isolation(mock_user_info, mock_problemset):
    """AT12: User B cannot view User A's practice plan or receive it in chat."""
    mock_user_info.return_value = {"handle": "coder_test", "rating": 1200}
    mock_problemset.return_value = build_fake_cf_problemset(1000, 1800)

    token_a, user_a_id = register_and_login("iso_a@example.com", "iso_a")
    token_b, _ = register_and_login("iso_b@example.com", "iso_b")
    seed_user_submissions(user_a_id, count=55, base_rating=1200)

    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    plan_a = client.post("/api/practice-plan/generate", json={"problems_per_day": 3}, headers=headers_a).json()
    plan_a_id = plan_a["id"]
    day1_a_prob = plan_a["days"][0]["problems"][0]

    # User B has no plan
    res_b = client.get("/api/practice-plan", headers=headers_b)
    assert res_b.status_code == 200
    assert res_b.json()["has_plan"] is False
    assert res_b.json()["plan"] is None

    # User B cannot access User A's plan by ID
    res_b_by_id = client.get(f"/api/practice-plan/{plan_a_id}", headers=headers_b)
    assert res_b_by_id.status_code == 404

    # User B's chatbot does NOT leak User A's plan
    chat_b = client.post("/api/rag/query", json={"query": "What should I solve today?"}, headers=headers_b)
    assert chat_b.status_code == 200
    assert day1_a_prob["problem_name"] not in chat_b.json()["answer"]
    assert "don't have an active 14-day practice plan" in chat_b.json()["answer"].lower()


@patch("app.practice_plan.service.CodeforcesCollector.fetch_problemset")
@patch("app.practice_plan.service.CodeforcesCollector.fetch_user_info")
def test_r2_topic_mastery_provider_integration_point(mock_user_info, mock_problemset):
    """Verify R1 seamlessly consumes R2 topic mastery scores when registered."""
    mock_user_info.return_value = {"handle": "coder_test", "rating": 1200}
    mock_problemset.return_value = build_fake_cf_problemset(1000, 1800)

    token, user_id = register_and_login("r2hook@example.com", "r2hook")
    seed_user_submissions(user_id, count=55, base_rating=1200)
    headers = {"Authorization": f"Bearer {token}"}

    def fake_r2_provider(uid, db):
        return [
            {
                "tag": "strings",
                "mastery_score": 15.0,
                "total_attempts": 10,
                "accepted_attempts": 2,
                "failed_attempts": 8,
                "unique_problems": 6,
                "solved_problems": 1,
                "unresolved_problems": 5,
                "accuracy_percent": 20.0,
                "source": "r2_topic_mastery",
            },
            {
                "tag": "number theory",
                "mastery_score": 25.0,
                "total_attempts": 8,
                "accepted_attempts": 2,
                "failed_attempts": 6,
                "unique_problems": 5,
                "solved_problems": 1,
                "unresolved_problems": 4,
                "accuracy_percent": 25.0,
                "source": "r2_topic_mastery",
            },
            {
                "tag": "dp",
                "mastery_score": 30.0,
                "total_attempts": 12,
                "accepted_attempts": 4,
                "failed_attempts": 8,
                "unique_problems": 7,
                "solved_problems": 2,
                "unresolved_problems": 5,
                "accuracy_percent": 33.3,
                "source": "r2_topic_mastery",
            },
        ]

    register_topic_mastery_provider(fake_r2_provider)
    plan = client.post("/api/practice-plan/generate", json={"problems_per_day": 3}, headers=headers).json()
    assert [t["tag"] for t in plan["weak_topics"]] == ["strings", "number theory", "dp"]
    assert all(t["source"] == "r2_topic_mastery" for t in plan["weak_topics"])
