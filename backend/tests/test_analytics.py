from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.main import app
from app.db import Base, get_db
from app.models.profile import PlatformProfile
from app.models.submission import SubmissionRecord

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


def seed_rich_user_data(user_id: str):
    db = TestingSessionLocal()
    try:
        db.add_all(
            [
                PlatformProfile(user_id=user_id, platform="codeforces", handle="cf_hero"),
                PlatformProfile(user_id=user_id, platform="leetcode", handle="lc_hero"),
                PlatformProfile(user_id=user_id, platform="codechef", handle="cc_hero"),
            ]
        )

        subs = [
            # Codeforces problem 100A: 2 ACCEPTED + 1 WRONG_ANSWER -> 1 unique solved!
            SubmissionRecord(
                id=f"{user_id}_cf_1",
                user_id=user_id,
                platform="codeforces",
                problem_id="100A",
                problem_title="DP Classic",
                problem_url="https://codeforces.com/problemset/problem/100/A",
                submission_id="cf1",
                language="cpp",
                verdict="WRONG_ANSWER",
                difficulty="1200",
                tags=["dp", "greedy"],
                submitted_at="2026-08-01T10:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            SubmissionRecord(
                id=f"{user_id}_cf_2",
                user_id=user_id,
                platform="codeforces",
                problem_id="100A",
                problem_title="DP Classic",
                problem_url="https://codeforces.com/problemset/problem/100/A",
                submission_id="cf2",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1200",
                tags=["dp", "greedy"],
                submitted_at="2026-08-01T11:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            SubmissionRecord(
                id=f"{user_id}_cf_3",
                user_id=user_id,
                platform="codeforces",
                problem_id="100A",
                problem_title="DP Classic",
                problem_url="https://codeforces.com/problemset/problem/100/A",
                submission_id="cf3",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1200",
                tags=["dp", "greedy"],
                submitted_at="2026-08-02T11:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            # Codeforces problem 200B: TLE + RTE (unresolved)
            SubmissionRecord(
                id=f"{user_id}_cf_4",
                user_id=user_id,
                platform="codeforces",
                problem_id="200B",
                problem_title="Hard Graph",
                problem_url="https://codeforces.com/problemset/problem/200/B",
                submission_id="cf4",
                language="cpp",
                verdict="TIME_LIMIT_EXCEEDED",
                difficulty="1600",
                tags=["graphs", "dfs and similar"],
                submitted_at="2026-08-03T12:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            SubmissionRecord(
                id=f"{user_id}_cf_5",
                user_id=user_id,
                platform="codeforces",
                problem_id="200B",
                problem_title="Hard Graph",
                problem_url="https://codeforces.com/problemset/problem/200/B",
                submission_id="cf5",
                language="cpp",
                verdict="RUNTIME_ERROR",
                difficulty="1600",
                tags=["graphs", "dfs and similar"],
                submitted_at="2026-08-03T12:30:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            # Codeforces problem 300C: 2100 rated, ACCEPTED
            SubmissionRecord(
                id=f"{user_id}_cf_6",
                user_id=user_id,
                platform="codeforces",
                problem_id="300C",
                problem_title="Master Tree",
                problem_url="https://codeforces.com/problemset/problem/300/C",
                submission_id="cf6",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="2100",
                tags=["trees", "binary search"],
                submitted_at="2026-09-01T09:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            # Codeforces problem 400A: 900 rated, ACCEPTED, *special only -> Unclassified!
            SubmissionRecord(
                id=f"{user_id}_cf_7",
                user_id=user_id,
                platform="codeforces",
                problem_id="400A",
                problem_title="Special Untyped",
                problem_url="https://codeforces.com/problemset/problem/400/A",
                submission_id="cf7",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="900",
                tags=["*special"],
                submitted_at="2026-09-02T09:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            # LeetCode problem with SAME ID "100A" as CF -> MUST count separately!
            SubmissionRecord(
                id=f"{user_id}_lc_1",
                user_id=user_id,
                platform="leetcode",
                problem_id="100A",
                problem_title="Same ID On LeetCode",
                problem_url="https://leetcode.com/problems/100a/",
                submission_id="lc1",
                language="python",
                verdict="ACCEPTED",
                difficulty=None,
                tags=[],
                submitted_at="2026-09-03T15:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
            # CodeChef submission using real CodeChef timestamp format '08:42 PM 16/09/26'
            SubmissionRecord(
                id=f"{user_id}_cc_1",
                user_id=user_id,
                platform="codechef",
                problem_id="TESTPROB",
                problem_title="Chef Problem",
                problem_url="https://www.codechef.com/problems/TESTPROB",
                submission_id="cc1",
                language="cpp",
                verdict="ACCEPTED",
                difficulty=None,
                tags=[],
                submitted_at="08:42 PM 16/09/26",
                code="// meta",
                code_source="api_metadata",
            ),
            # Extra CF accepted in Sept so acceptance rate trend improved (Aug: 2/5=40%, Sep: 4/4=100%)
            SubmissionRecord(
                id=f"{user_id}_cf_8",
                user_id=user_id,
                platform="codeforces",
                problem_id="500A",
                problem_title="Math Easy",
                problem_url="https://codeforces.com/problemset/problem/500/A",
                submission_id="cf8",
                language="cpp",
                verdict="ACCEPTED",
                difficulty="1000",
                tags=["math", "implementation"],
                submitted_at="2026-09-10T10:00:00Z",
                code="// meta",
                code_source="api_metadata",
            ),
        ]
        db.add_all(subs)
        db.commit()
    finally:
        db.close()


def test_analytics_requires_authentication():
    """AT8: Unauthenticated requests to all analytics endpoints return 401."""
    endpoints = [
        "/api/analytics/overview",
        "/api/analytics/platforms",
        "/api/analytics/topics",
        "/api/analytics/difficulty",
        "/api/analytics/activity",
        "/api/analytics/insights",
        "/api/analytics/report",
        "/api/analytics/report/pdf",
    ]
    for ep in endpoints:
        res = client.get(ep)
        assert res.status_code == 401, f"{ep} returned {res.status_code}"


@patch("app.analytics.service.CodeforcesCollector.fetch_user_info")
def test_overall_unique_solved_and_acceptance_rate(mock_cf_info):
    """AT1, AT2, AT6: Verify overview counts, unique solved deduplication, and acceptance rate."""
    mock_cf_info.return_value = {"handle": "cf_hero", "rating": 1450, "rank": "specialist"}
    token, user_id = register_and_login("an1@example.com", "an1")
    seed_rich_user_data(user_id)
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/api/analytics/overview", headers=headers)
    assert res.status_code == 200
    ov = res.json()

    assert ov["has_data"] is True
    assert ov["total_submissions"] == 10
    # Unique attempted: CF(100A, 200B, 300C, 400A, 500A)=5, LC(100A)=1, CC(TESTPROB)=1 -> 7
    assert ov["unique_problems_attempted"] == 7
    # Unique solved: CF(100A, 300C, 400A, 500A)=4, LC(100A)=1, CC(TESTPROB)=1 -> 6
    assert ov["unique_problems_solved"] == 6
    # Accepted attempts = 7 (100A counted twice as submissions, once as unique solved!)
    assert ov["accepted_submissions"] == 7
    assert ov["wrong_answers"] == 1
    assert ov["time_limit_exceeded"] == 1
    assert ov["runtime_errors"] == 1
    assert ov["acceptance_rate"] == 70.0
    assert ov["connected_platforms_count"] == 3
    assert ov["codeforces_rating"] == 1450
    assert ov["codeforces_rank"] == "specialist"


@patch("app.analytics.service.CodeforcesCollector.fetch_user_info")
def test_platform_wise_statistics(mock_cf_info):
    """AT3: Verify platform-wise breakdown including CodeChef date parsing and ID separation."""
    mock_cf_info.return_value = {"handle": "cf_hero", "rating": 1450, "rank": "specialist"}
    token, user_id = register_and_login("an2@example.com", "an2")
    seed_rich_user_data(user_id)
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/api/analytics/platforms", headers=headers)
    assert res.status_code == 200
    data = res.json()
    by_plat = {p["platform"]: p for p in data["platforms"]}

    cf = by_plat["codeforces"]
    assert cf["total_submissions"] == 8
    assert cf["unique_problems_attempted"] == 5
    assert cf["unique_problems_solved"] == 4
    assert cf["accepted_submissions"] == 5
    assert cf["acceptance_rate"] == 62.5
    assert cf["most_recent_submission_date"] == "2026-09-10"
    assert "1450" in cf["platform_rating_value"]

    lc = by_plat["leetcode"]
    assert lc["total_submissions"] == 1
    assert lc["unique_problems_solved"] == 1
    assert lc["most_recent_submission_date"] == "2026-09-03"

    cc = by_plat["codechef"]
    assert cc["total_submissions"] == 1
    assert cc["unique_problems_solved"] == 1
    assert cc["most_recent_submission_date"] == "2026-09-16"


def test_topic_wise_statistics_and_no_double_counting():
    """AT4: Verify canonical grouping, no intra-category double-counting, and Unclassified."""
    token, user_id = register_and_login("an3@example.com", "an3")
    seed_rich_user_data(user_id)
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/api/analytics/topics", headers=headers)
    assert res.status_code == 200
    data = res.json()
    by_topic = {t["topic"]: t for t in data["topics"]}

    # Graphs has BOTH "graphs" and "dfs and similar" on 200B -> MUST count as 1 unique problem attempted!
    assert by_topic["Graphs"]["unique_problems_attempted"] == 1
    assert by_topic["Graphs"]["unique_problems_solved"] == 0
    assert by_topic["Graphs"]["failed_submissions"] == 2

    # DP appears on 3 subs for 100A -> MUST count as 1 unique problem solved!
    assert by_topic["Dynamic Programming"]["unique_problems_solved"] == 1
    assert by_topic["Greedy"]["unique_problems_solved"] == 1
    assert by_topic["Trees"]["unique_problems_solved"] == 1
    assert by_topic["Binary Search"]["unique_problems_solved"] == 1
    assert by_topic["Mathematics"]["unique_problems_solved"] == 1
    assert by_topic["Implementation"]["unique_problems_solved"] == 1

    # Unclassified: CF 400A (*special only) + LC 100A + CC TESTPROB = 3 solved
    assert data["unclassified_solved"] == 3
    assert data["has_topic_metadata"] is True
    assert any(t["topic"] == "Graphs" for t in data["improvement_topics"])


def test_difficulty_distribution_and_separation():
    """AT5: Verify Codeforces rating bands, highest/avg solved rating, and separate platforms."""
    token, user_id = register_and_login("an4@example.com", "an4")
    seed_rich_user_data(user_id)
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/api/analytics/difficulty", headers=headers)
    assert res.status_code == 200
    diff = res.json()
    by_band = {b["band"]: b for b in diff["codeforces_bands"]}

    assert by_band["Below 1000"]["unique_problems_solved"] == 1       # 900
    assert by_band["1000–1199"]["unique_problems_solved"] == 1        # 1000
    assert by_band["1200–1399"]["unique_problems_solved"] == 1        # 1200
    assert by_band["1600–1799"]["unique_problems_attempted"] == 1     # 1600 (unresolved)
    assert by_band["1600–1799"]["unique_problems_solved"] == 0
    assert by_band["2000 and above"]["unique_problems_solved"] == 1   # 2100

    assert diff["codeforces_highest_rating_solved"] == 2100
    assert diff["codeforces_average_rating_solved"] == 1300.0  # (900+1000+1200+2100)/4
    assert len(diff["other_platforms"]) == 3
    assert {p["platform"] for p in diff["other_platforms"]} == {"leetcode", "codechef", "atcoder"}


def test_empty_user_data_and_safe_zero_division():
    """AT7: Empty user returns clean zeros, empty lists, and non-crashing insights."""
    token, _ = register_and_login("empty@example.com", "emptyusr")
    headers = {"Authorization": f"Bearer {token}"}

    ov = client.get("/api/analytics/overview", headers=headers).json()
    assert ov["has_data"] is False
    assert ov["total_submissions"] == 0
    assert ov["unique_problems_solved"] == 0
    assert ov["acceptance_rate"] == 0.0

    ins = client.get("/api/analytics/insights", headers=headers).json()
    assert ins["has_sufficient_data"] is False
    assert ins["insufficient_data_message"] is not None

    pdf_res = client.get("/api/analytics/report/pdf", headers=headers)
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.content.startswith(b"%PDF-")


@patch("app.analytics.service.CodeforcesCollector.fetch_user_info")
def test_user_isolation(mock_cf_info):
    """AT8: User B cannot see User A's statistics or insights."""
    mock_cf_info.return_value = {"handle": "cf_hero", "rating": 1450, "rank": "specialist"}
    token_a, user_a_id = register_and_login("iso_an_a@example.com", "iso_an_a")
    token_b, _ = register_and_login("iso_an_b@example.com", "iso_an_b")
    seed_rich_user_data(user_a_id)

    ov_a = client.get("/api/analytics/overview", headers={"Authorization": f"Bearer {token_a}"}).json()
    ov_b = client.get("/api/analytics/overview", headers={"Authorization": f"Bearer {token_b}"}).json()

    assert ov_a["total_submissions"] == 10
    assert ov_b["total_submissions"] == 0
    assert ov_b["unique_problems_solved"] == 0


@patch("app.analytics.service.CodeforcesCollector.fetch_user_info")
def test_pdf_generation_and_download_response(mock_cf_info):
    """AT9 & AT10: PDF endpoint generates valid multi-page PDF with attachment headers."""
    mock_cf_info.return_value = {"handle": "cf_hero", "rating": 1450, "rank": "specialist"}
    token, user_id = register_and_login("pdfuser@example.com", "pdf_hero")
    seed_rich_user_data(user_id)
    headers = {"Authorization": f"Bearer {token}"}

    # Verify insights & trend calculation too
    act = client.get("/api/analytics/activity", headers=headers).json()
    assert act["recent_trend"]["direction"] == "improved"
    assert act["most_active_day"]["date"] == "2026-08-03"  # Tie (2 subs) broken in favor of more recent date
    assert act["most_active_day"]["count"] == 2
    assert act["longest_streak"] == 3  # Aug 1, Aug 2, Aug 3

    res = client.get("/api/analytics/report/pdf", headers=headers)
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    disp = res.headers.get("content-disposition", "")
    assert "attachment" in disp
    assert "CodeRecall_AI_Report_pdf_hero_" in disp
    assert disp.endswith('.pdf"')
    assert res.content.startswith(b"%PDF-")
    assert len(res.content) > 4000  # Contains styled tables, vector charts, and multiple sections
