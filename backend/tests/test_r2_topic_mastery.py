from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.main import app
from app.db import Base, get_db
from app.models.github_analysis import GitHubSolutionAnalysis
from app.models.submission import SubmissionRecord
from app.analytics.topic_mastery import (
    compute_topic_mastery_records,
    normalize_difficulty_within_platform,
    r2_mastery_provider_for_r1,
)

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
    app.dependency_overrides[get_db] = override_get_db
    Base.metadata.create_all(bind=engine)
    yield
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


def test_four_factor_weighted_formula_and_bounds():
    """Verify exact weighted formula (0.35/0.25/0.20/0.20), bounds [0,100], and multiple tags."""
    _, uid = register_and_login("tm1@example.com", "tm1")
    now = datetime.now(timezone.utc)
    db = TestingSessionLocal()
    try:
        # Problem 1 (CF 1800, recent, first-try AC, multi-tag dp + greedy)
        db.add(
            SubmissionRecord(
                id=f"{uid}_cf_1",
                user_id=uid,
                platform="codeforces",
                problem_id="100A",
                problem_title="Hard DP",
                problem_url="https://codeforces.com/problemset/problem/100/A",
                submission_id="1",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1800",
                tags=["dp", "greedy"],
                submitted_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// code",
                code_source="user_upload",
            )
        )
        # Problem 2 (CF 1400, WA then AC, dp only) -> attempts_before_ac = 2
        db.add(
            SubmissionRecord(
                id=f"{uid}_cf_2",
                user_id=uid,
                platform="codeforces",
                problem_id="101B",
                problem_title="Med DP WA",
                problem_url="https://codeforces.com/problemset/problem/101/B",
                submission_id="2",
                language="cpp",
                verdict="WRONG_ANSWER",
                difficulty="1400",
                tags=["dp"],
                submitted_at=(now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// code",
                code_source="user_upload",
            )
        )
        db.add(
            SubmissionRecord(
                id=f"{uid}_cf_3",
                user_id=uid,
                platform="codeforces",
                problem_id="101B",
                problem_title="Med DP AC",
                problem_url="https://codeforces.com/problemset/problem/101/B",
                submission_id="3",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1400",
                tags=["dp"],
                submitted_at=(now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// code",
                code_source="user_upload",
            )
        )
        # Duplicate submission_id="3" -> MUST NOT distort attempts or score!
        db.add(
            SubmissionRecord(
                id=f"{uid}_cf_3_dup",
                user_id=uid,
                platform="codeforces",
                problem_id="101B",
                problem_title="Med DP AC",
                problem_url="https://codeforces.com/problemset/problem/101/B",
                submission_id="3",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1400",
                tags=["dp"],
                submitted_at=(now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// code",
                code_source="user_upload",
            )
        )
        db.commit()

        records = compute_topic_mastery_records(uid, db, reference_now=now)
        by_tag = {r["tag"]: r for r in records}
        dp = by_tag["dp"]

        assert dp["unique_problems"] == 2
        assert dp["accepted_problems"] == 2
        assert dp["total_attempts"] == 3  # Duplicate ignored!
        assert dp["avg_attempts_before_ac"] == 1.5  # (1 + 2) / 2
        assert 0.0 <= dp["mastery_score"] <= 100.0
        expected = round(
            0.35 * dp["acceptance_score"]
            + 0.25 * dp["attempts_efficiency_score"]
            + 0.20 * dp["difficulty_score"]
            + 0.20 * dp["recency_score"],
            1,
        )
        assert dp["mastery_score"] == expected
        assert dp["confidence_level"] == "Medium"
        assert "greedy" in by_tag  # Multi-tag problem counted under both tags!
    finally:
        db.close()


def test_unsolved_missing_difficulty_recency_and_platform_scales():
    """Verify unsolved handling, neutral fallback when difficulty missing, recency decay, and platform separation."""
    _, uid = register_and_login("tm2@example.com", "tm2")
    now = datetime.now(timezone.utc)
    db = TestingSessionLocal()
    try:
        # Recent unsolved graph problem
        db.add(
            SubmissionRecord(
                id=f"{uid}_cf_u1",
                user_id=uid,
                platform="codeforces",
                problem_id="200A",
                problem_title="Unsolved Graph",
                problem_url="https://codeforces.com/problemset/problem/200/A",
                submission_id="2001",
                language="cpp",
                verdict="WRONG_ANSWER",
                difficulty=None,
                tags=["graphs"],
                submitted_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// meta",
                code_source="api_metadata",
            )
        )
        # Very old solved sorting problem (no difficulty)
        db.add(
            SubmissionRecord(
                id=f"{uid}_lc_old",
                user_id=uid,
                platform="leetcode",
                problem_id="sort-colors",
                problem_title="Sort Colors",
                problem_url="https://leetcode.com/problems/sort-colors/",
                submission_id="3001",
                language="python",
                verdict="ACCEPTED",
                difficulty=None,
                tags=["sortings"],
                submitted_at=(now - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// meta",
                code_source="api_metadata",
            )
        )
        # GitHub-only analysis for graphs -> MUST NOT count as platform submission!
        db.add(
            GitHubSolutionAnalysis(
                user_id=uid,
                repo_full_name="u/repo",
                file_path="graphs/bfs.cpp",
                problem_key="github:bfs",
                platform="github",
                problem_id="bfs",
                problem_title="BFS",
                problem_url="https://github.com/u/repo/blob/main/graphs/bfs.cpp",
                detected_algorithms=["Graphs"],
                detected_approaches=[{"approach": "BFS", "confidence": "confirmed", "evidence": "queue"}],
                primary_approach="BFS",
                analysis_status="analysed",
            )
        )
        db.commit()

        records = compute_topic_mastery_records(uid, db, reference_now=now)
        by_tag = {r["tag"]: r for r in records}

        graphs = by_tag["graphs"]
        assert graphs["accepted_problems"] == 0
        assert graphs["attempts_efficiency_score"] == 0.0
        assert graphs["difficulty_available"] is False
        assert graphs["difficulty_score"] == 50.0  # Documented neutral fallback
        assert graphs["github_only_solutions"] == 1
        assert graphs["total_attempts"] == 1  # GitHub file NOT counted as platform submission!

        old_sort = by_tag["sortings"]
        assert old_sort["recency_score"] < 1.0  # Heavily decayed after 365 days!

        # Separate platform normalization
        assert normalize_difficulty_within_platform("codeforces", "1400") == 50.0
        assert normalize_difficulty_within_platform("leetcode", "Hard") == 92.0
        assert normalize_difficulty_within_platform("leetcode", "Easy") == 35.0
        assert normalize_difficulty_within_platform("codechef", "1600") == 50.0
    finally:
        db.close()


def test_topic_mastery_api_user_isolation_and_r1_provider():
    """Verify endpoints require auth, isolate users, and feed R1 provider cleanly."""
    assert client.get("/api/analytics/topic-mastery").status_code == 401

    token_a, uid_a = register_and_login("tma@example.com", "tma")
    token_b, _ = register_and_login("tmb@example.com", "tmb")
    db = TestingSessionLocal()
    try:
        db.add(
            SubmissionRecord(
                id=f"{uid_a}_cf_a1",
                user_id=uid_a,
                platform="codeforces",
                problem_id="300A",
                problem_title="User A Math",
                problem_url="https://codeforces.com/problemset/problem/300/A",
                submission_id="a1",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1200",
                tags=["math"],
                submitted_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                code="// code",
                code_source="user_upload",
            )
        )
        db.commit()
        r1_rows = r2_mastery_provider_for_r1(uid_a, db)
        assert r1_rows and r1_rows[0]["source"] == "r2_topic_mastery"
    finally:
        db.close()

    res_a = client.get("/api/analytics/topic-mastery", headers={"Authorization": f"Bearer {token_a}"})
    assert res_a.status_code == 200
    assert res_a.json()["total_topics"] == 1
    assert res_a.json()["topics"][0]["tag"] == "math"

    one_a = client.get("/api/analytics/topic-mastery/math", headers={"Authorization": f"Bearer {token_a}"})
    assert one_a.status_code == 200
    assert one_a.json()["formula_version"] == "r2-v1.0"

    res_b = client.get("/api/analytics/topic-mastery", headers={"Authorization": f"Bearer {token_b}"})
    assert res_b.status_code == 200
    assert res_b.json()["total_topics"] == 0
    assert res_b.json()["has_data"] is False

    one_b = client.get("/api/analytics/topic-mastery/math", headers={"Authorization": f"Bearer {token_b}"})
    assert one_b.status_code == 404
