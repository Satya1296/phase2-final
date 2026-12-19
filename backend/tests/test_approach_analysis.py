from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.main import app
from app.db import Base, get_db
from app.models.source_code import SubmissionSourceCode
from app.models.submission import SubmissionRecord
from app.analytics.approach_analyzer import invalidate_approach_cache, get_approach_cache_version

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


def add_submission_with_code(
    db,
    user_id: str,
    sub_id: str,
    platform: str,
    problem_id: str,
    title: str,
    tags: list[str],
    code: str | None,
    verdict: str = "ACCEPTED",
    language: str = "cpp",
):
    rec_id = f"{user_id}_{platform}_{sub_id}"
    rec = SubmissionRecord(
        id=rec_id,
        user_id=user_id,
        platform=platform,
        problem_id=problem_id,
        problem_title=title,
        problem_url=f"https://codeforces.com/problemset/problem/{problem_id[:-1]}/{problem_id[-1]}",
        submission_id=sub_id,
        submission_url=f"https://codeforces.com/contest/{problem_id[:-1]}/submission/{sub_id}",
        language=language,
        verdict=verdict,
        tags=tags,
        submitted_at="2026-09-10T10:00:00Z",
        code=code if code is not None else "// Source code not provided by Codeforces user.status API endpoint",
        code_source="user_upload" if code is not None else "api_metadata",
    )
    db.add(rec)
    if code is not None:
        db.add(
            SubmissionSourceCode(
                user_id=user_id,
                submission_id=rec_id,
                language=language,
                source_code=code,
            )
        )
    db.commit()
    return rec_id


DP_MEMO_CODE = """
int memo[1005];
int solve(int i) {
    if (i <= 1) return i;
    if (memo[i] != -1) return memo[i];
    return memo[i] = solve(i - 1) + solve(i - 2);
}
"""

DP_2D_TAB_CODE = """
int dp[105][105];
int main() {
    for (int i = 1; i <= n; i++) {
        for (int j = 1; j <= m; j++) {
            dp[i][j] = max(dp[i-1][j], dp[i][j-1]);
        }
    }
}
"""

GRAPH_BFS_CODE = """
void bfs(int s) {
    queue<int> q;
    vector<bool> visited(n, false);
    q.push(s);
    visited[s] = true;
    while (!q.empty()) {
        int u = q.front(); q.pop();
        for (int v : adj[u]) {
            if (!visited[v]) { visited[v] = true; q.push(v); }
        }
    }
}
"""

GRAPH_DIJKSTRA_CODE = """
void dijkstra(int s) {
    priority_queue<pair<int,int>, vector<pair<int,int>>, greater<>> pq;
    pq.push({0, s});
    while (!pq.empty()) {
        auto [d, u] = pq.top(); pq.pop();
        for (auto [v, w] : adj[u]) {
            if (dist[u] + w < dist[v]) {
                dist[v] = dist[u] + w;
                pq.push({dist[v], v});
            }
        }
    }
}
"""

MULTI_APPROACH_CODE = """
int pref[100005];
int main() {
    sort(a.begin(), a.end());
    for (int i = 1; i <= n; i++) pref[i] = pref[i-1] + a[i-1];
    int idx = lower_bound(pref, pref + n, target) - pref;
    return idx;
}
"""


def test_1_dp_approach_detection_and_duplicate_deduplication():
    """AT1 & AT4: Detect DP Memoization & Tabulation and deduplicate repeated accepted submissions."""
    token, uid = register_and_login("dp@example.com", "dpuser")
    db = TestingSessionLocal()
    try:
        # Same problem 100A submitted TWICE -> MUST count as 1 unique problem!
        add_submission_with_code(db, uid, "1", "codeforces", "100A", "Fib Memo", ["dp"], DP_MEMO_CODE)
        add_submission_with_code(db, uid, "2", "codeforces", "100A", "Fib Memo", ["dp"], DP_MEMO_CODE)
        # Second unique DP memo problem
        add_submission_with_code(db, uid, "3", "codeforces", "101B", "Coins Memo", ["dp"], DP_MEMO_CODE)
        # Third unique DP problem using 2D tabulation
        add_submission_with_code(db, uid, "4", "codeforces", "102C", "Grid LCS", ["dp"], DP_2D_TAB_CODE)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    res = client.get("/api/analytics/approaches/Dynamic Programming", headers=headers)
    assert res.status_code == 200
    dp = res.json()

    assert dp["analysed_problems_count"] == 3  # NOT 4!
    assert dp["most_used_approach"] == "Top-down DP / Memoization"
    assert dp["most_used_count"] == 2
    assert dp["most_used_percentage"] == round((2 / 3) * 100.0, 1)
    assert dp["confidence_level"] == "high"
    app_names = {a["approach"] for a in dp["approaches"]}
    assert "Bottom-up DP / Tabulation" in app_names
    assert "2D DP" in app_names
    assert len(dp["example_submissions"]) == 2
    assert dp["example_submissions"][0]["problem_url"].startswith("https://codeforces.com/")


def test_2_graph_approach_detection_and_habit_comparison():
    """AT2: Detect BFS and Dijkstra and report BFS preference habit."""
    token, uid = register_and_login("graph@example.com", "graphuser")
    db = TestingSessionLocal()
    try:
        add_submission_with_code(db, uid, "10", "codeforces", "200A", "Maze BFS 1", ["graphs"], GRAPH_BFS_CODE)
        add_submission_with_code(db, uid, "11", "codeforces", "201B", "Maze BFS 2", ["graphs"], GRAPH_BFS_CODE)
        add_submission_with_code(db, uid, "12", "codeforces", "202C", "Weighted Paths", ["graphs"], GRAPH_DIJKSTRA_CODE)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    summary = client.get("/api/analytics/approaches", headers=headers).json()
    graphs = next(a for a in summary["algorithms"] if a["algorithm"] == "Graphs")
    assert graphs["most_used_approach"] == "BFS"
    assert graphs["most_used_count"] == 2
    assert any(a["approach"] == "Dijkstra's Algorithm" for a in graphs["approaches"])
    assert any("prefer bfs over dfs" in h["observation"].lower() for h in summary["coding_habits"])


def test_3_multiple_approaches_in_one_problem():
    """AT3: Detect multiple techniques within a single source-code submission."""
    token, uid = register_and_login("multi@example.com", "multiuser")
    db = TestingSessionLocal()
    try:
        add_submission_with_code(
            db, uid, "20", "codeforces", "300A", "Range Bisect", ["binary search", "greedy"], MULTI_APPROACH_CODE
        )
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    bs = client.get("/api/analytics/approaches/Binary Search", headers=headers).json()
    assert bs["multi_approach_problems"] == 1
    names = {a["approach"] for a in bs["approaches"]}
    assert "Prefix Sum" in names
    assert "Lower Bound / Upper Bound" in names


def test_5_and_6_missing_code_and_insufficient_evidence():
    """AT5 & AT6: Never guess approaches from tags when code is missing; single problem is low confidence."""
    token, uid = register_and_login("nocode@example.com", "nocodeuser")
    db = TestingSessionLocal()
    try:
        # Metadata-only DP problem -> MUST show insufficient code!
        add_submission_with_code(db, uid, "30", "codeforces", "400A", "Meta Only DP", ["dp"], code=None)
        # Single coded Binary Search problem -> low confidence, NOT claimed as preferred habit!
        add_submission_with_code(db, uid, "31", "codeforces", "401B", "One BS", ["binary search"], MULTI_APPROACH_CODE)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    summary = client.get("/api/analytics/approaches", headers=headers).json()
    assert "Dynamic Programming" in summary["insufficient_evidence_algorithms"]

    dp = next(a for a in summary["algorithms"] if a["algorithm"] == "Dynamic Programming")
    assert dp["analysed_problems_count"] == 0
    assert dp["most_used_approach"] is None
    assert dp["confidence_level"] == "insufficient"

    bs = next(a for a in summary["algorithms"] if a["algorithm"] == "Binary Search")
    assert bs["confidence_level"] == "low"
    assert not any("binary search" in h["algorithm"].lower() for h in summary["coding_habits"])


def test_7_user_isolation():
    """AT7: User B cannot view User A's approach patterns or example submissions."""
    token_a, uid_a = register_and_login("ap_a@example.com", "ap_a")
    token_b, _ = register_and_login("ap_b@example.com", "ap_b")
    db = TestingSessionLocal()
    try:
        add_submission_with_code(db, uid_a, "40", "codeforces", "500A", "Secret DP", ["dp"], DP_MEMO_CODE)
    finally:
        db.close()

    headers_b = {"Authorization": f"Bearer {token_b}"}
    sum_b = client.get("/api/analytics/approaches", headers=headers_b).json()
    assert sum_b["has_source_code"] is False
    assert sum_b["total_solved_with_source_code"] == 0

    ex_b = client.get("/api/analytics/approaches/Dynamic Programming/examples", headers=headers_b)
    assert ex_b.status_code == 404


def test_8_pdf_includes_approach_analysis_section():
    """AT8: Downloadable PDF includes Personalized Algorithm Approach Analysis."""
    token, uid = register_and_login("pdfap@example.com", "pdfap")
    db = TestingSessionLocal()
    try:
        add_submission_with_code(db, uid, "50", "codeforces", "600A", "DP Memo PDF", ["dp"], DP_MEMO_CODE)
        add_submission_with_code(db, uid, "51", "codeforces", "601B", "DP Memo PDF 2", ["dp"], DP_MEMO_CODE)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    res = client.get("/api/analytics/report/pdf", headers=headers)
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF-")
    assert len(res.content) > 6000  # Includes full analytics + Section 9 approach analysis


@patch("app.main.index_submission_for_user")
def test_9_cache_refresh_after_source_code_upload(mock_index):
    """AT9: Uploading new source code invalidates cache and refreshes detected approaches."""
    token, uid = register_and_login("cache@example.com", "cacheuser")
    db = TestingSessionLocal()
    try:
        rec_id = add_submission_with_code(db, uid, "60", "codeforces", "700A", "Cache DP", ["dp"], code=None)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    v_before = get_approach_cache_version(uid)
    before = client.get("/api/analytics/approaches", headers=headers).json()
    assert before["total_solved_with_source_code"] == 0

    # Upload real source code via existing endpoint
    up = client.post(
        f"/api/submissions/{rec_id}/source-code",
        json={"source_code": DP_MEMO_CODE, "language": "cpp"},
        headers=headers,
    )
    assert up.status_code == 201
    assert get_approach_cache_version(uid) > v_before

    after = client.get("/api/analytics/approaches", headers=headers).json()
    assert after["total_solved_with_source_code"] == 1
    dp = next(a for a in after["algorithms"] if a["algorithm"] == "Dynamic Programming")
    assert dp["most_used_approach"] == "Top-down DP / Memoization"

    # Also confirm suggestions endpoint works
    sugs = client.get("/api/analytics/approaches/suggestions", headers=headers)
    assert sugs.status_code == 200
    assert len(sugs.json()) >= 1
