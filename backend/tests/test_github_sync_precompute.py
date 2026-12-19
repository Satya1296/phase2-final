from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.main import app
from app.db import Base, get_db
from app.models.github_analysis import GitHubSolutionAnalysis, UserAlgorithmStats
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


def connect_gh_and_seed_sub(user_id: str, repo: str = "dev/cp-solutions"):
    db = TestingSessionLocal()
    try:
        db.add(PlatformProfile(user_id=user_id, platform="github", handle=repo))
        db.add(
            SubmissionRecord(
                id=f"{user_id}_leetcode_100",
                user_id=user_id,
                platform="leetcode",
                problem_id="climbing-stairs",
                problem_title="Climbing Stairs",
                problem_url="https://leetcode.com/problems/climbing-stairs/",
                submission_id="lc_100",
                language="cpp",
                verdict="ACCEPTED",
                tags=[],
                submitted_at="2026-09-10T10:00:00Z",
                code="// Source code not provided by LeetCode public GraphQL API endpoint",
                code_source="api_metadata",
            )
        )
        db.commit()
    finally:
        db.close()


DP_MEMO_CODE = """
int memo[1005];
int solve(int n) {
    if (n <= 1) return 1;
    if (memo[n] != -1) return memo[n];
    return memo[n] = solve(n - 1) + solve(n - 2);
}
"""

DP_TAB_CODE = """
int dp[1005];
int climb(int n) {
    dp[0] = 1; dp[1] = 1;
    for (int i = 2; i <= n; i++) dp[i] = dp[i - 1] + dp[i - 2];
    return dp[n];
}
"""

BFS_CODE = """
void bfs(int s) {
    queue<int> q;
    vector<bool> visited(n, false);
    q.push(s); visited[s] = true;
    while (!q.empty()) {
        int u = q.front(); q.pop();
        for (int v : adj[u]) {
            if (!visited[v]) { visited[v] = true; q.push(v); }
        }
    }
}
"""


@patch("app.analytics.github_sync_service.GitHubCollector.fetch_file_content")
@patch("app.analytics.github_sync_service.GitHubCollector.list_repository_solution_files")
def test_first_sync_repeat_sync_modify_add_and_duplicate_prevention(mock_list, mock_fetch):
    token, uid = register_and_login("ghsync@example.com", "ghsync_user")
    connect_gh_and_seed_sub(uid)
    headers = {"Authorization": f"Bearer {token}"}

    # 1. FIRST SYNC: 2 language files for SAME problem (70-climbing-stairs) + 1 graph BFS + 1 broken file
    file_contents = {
        "leetcode/70-climbing-stairs.cpp": DP_MEMO_CODE,
        "leetcode/70-climbing-stairs.py": DP_MEMO_CODE,  # Duplicate problem ID across languages!
        "codeforces/100A_maze.cpp": BFS_CODE,
        "leetcode/999-broken.cpp": "",  # Empty/unreadable -> MUST be marked failed, never invented!
    }
    mock_list.return_value = {
        "owner": "dev",
        "repo": "cp-solutions",
        "full_name": "dev/cp-solutions",
        "branch": "main",
        "files": [
            {"path": p, "filename": p.split("/")[-1], "language": p.split(".")[-1], "sha": f"sha1_{i}", "size": 200, "url": f"https://github.com/dev/cp-solutions/blob/main/{p}"}
            for i, p in enumerate(file_contents.keys())
        ],
    }
    mock_fetch.side_effect = lambda owner, repo, branch, file_path, token=None: file_contents[file_path]

    r1 = client.post("/api/platforms/github/sync", headers=headers)
    assert r1.status_code == 200
    s1 = r1.json()
    assert s1["state"] == "completed"
    assert s1["files_discovered"] == 4
    assert s1["files_analysed"] == 3
    assert s1["files_failed"] == 1
    assert s1["files_skipped"] == 0
    # 70-climbing-stairs.cpp + .py count as ONE unique problem + 100A_maze = 2 unique problems!
    assert s1["unique_problems_count"] == 2
    assert len(s1["failed_or_pending_files"]) == 1
    assert s1["failed_or_pending_files"][0]["file_path"] == "leetcode/999-broken.cpp"
    assert s1["failed_or_pending_files"][0]["status"] == "failed"

    # Dashboard /api/stats MUST immediately reflect precomputed counts!
    stats1 = client.get("/api/stats", headers=headers).json()
    assert stats1["total_submissions"] == 1  # Never created fake submissions!
    assert stats1["github_solutions_count"] == 2
    by_algo1 = {a["algorithm"]: a for a in stats1["precomputed_algorithm_counts"]}
    assert by_algo1["Dynamic Programming"]["unique_solutions_count"] == 1
    assert by_algo1["Dynamic Programming"]["most_used_approach"] == "Top-down DP / Memoization"
    assert by_algo1["Graphs"]["unique_solutions_count"] == 1
    assert by_algo1["Graphs"]["most_used_approach"] == "BFS"

    # Opening individual question MUST be read-only (does NOT increment counts or create duplicates!)
    view_res = client.get(f"/api/submissions/{uid}_leetcode_100/source-code", headers=headers)
    assert view_res.status_code == 200
    assert "memo" in view_res.json()["source_code"]

    stats_after_view = client.get("/api/stats", headers=headers).json()
    assert stats_after_view["github_solutions_count"] == 2
    assert {a["algorithm"]: a["unique_solutions_count"] for a in stats_after_view["precomputed_algorithm_counts"]} == {
        a["algorithm"]: a["unique_solutions_count"] for a in stats1["precomputed_algorithm_counts"]
    }

    # Approaches endpoint also reflects synced GitHub solutions right away!
    ap1 = client.get("/api/analytics/approaches", headers=headers).json()
    assert ap1["total_solved_with_source_code"] == 2

    # 2. REPEATED SYNC WITHOUT CHANGES: must skip all 3 analysed files and NOT increase counts!
    mock_fetch.reset_mock()
    r2 = client.post("/api/platforms/github/sync", headers=headers)
    assert r2.status_code == 200
    s2 = r2.json()
    assert s2["files_skipped"] == 3
    assert s2["files_analysed"] == 0
    assert s2["unique_problems_count"] == 2
    # Only the previously failed file was retried
    assert mock_fetch.call_count == 1

    # 3. MODIFIED SOLUTION: update 70-climbing-stairs.cpp & .py SHA/code -> Bottom-up DP / Tabulation
    file_contents["leetcode/70-climbing-stairs.cpp"] = DP_TAB_CODE
    file_contents["leetcode/70-climbing-stairs.py"] = DP_TAB_CODE
    mock_list.return_value["files"][0]["sha"] = "sha2_cpp_tab"
    mock_list.return_value["files"][1]["sha"] = "sha2_py_tab"
    # 4. NEWLY ADDED SOLUTION: add a brand new graph BFS file
    file_contents["codeforces/101B_grid.cpp"] = BFS_CODE
    mock_list.return_value["files"].append(
        {"path": "codeforces/101B_grid.cpp", "filename": "101B_grid.cpp", "language": "cpp", "sha": "sha2_new_grid", "size": 210, "url": "https://github.com/dev/cp-solutions/blob/main/codeforces/101B_grid.cpp"}
    )

    mock_fetch.reset_mock()
    r3 = client.post("/api/platforms/github/sync", headers=headers)
    assert r3.status_code == 200
    s3 = r3.json()
    assert s3["files_discovered"] == 5
    assert s3["files_skipped"] == 1  # 100A_maze.cpp unchanged -> skipped!
    assert s3["files_updated"] == 2  # 2 modified climbing-stairs files
    assert s3["files_analysed"] == 3  # 2 modified + 1 new
    assert s3["unique_problems_count"] == 3  # climbing-stairs (1) + 100A (1) + 101B (1)

    stats3 = client.get("/api/stats", headers=headers).json()
    by_algo3 = {a["algorithm"]: a for a in stats3["precomputed_algorithm_counts"]}
    assert by_algo3["Dynamic Programming"]["unique_solutions_count"] == 1
    assert by_algo3["Dynamic Programming"]["most_used_approach"] == "Bottom-up DP / Tabulation"
    assert by_algo3["Graphs"]["unique_solutions_count"] == 2
    assert by_algo3["Graphs"]["most_used_approach"] == "BFS"


@patch("app.analytics.github_sync_service.GitHubCollector.fetch_file_content")
@patch("app.analytics.github_sync_service.GitHubCollector.list_repository_solution_files")
def test_github_sync_user_isolation(mock_list, mock_fetch):
    token_a, uid_a = register_and_login("ghiso_a@example.com", "ghiso_a")
    token_b, _ = register_and_login("ghiso_b@example.com", "ghiso_b")
    connect_gh_and_seed_sub(uid_a, repo="alice/cp")

    mock_list.return_value = {
        "owner": "alice",
        "repo": "cp",
        "full_name": "alice/cp",
        "branch": "main",
        "files": [
            {"path": "cf/1A_bfs.cpp", "filename": "1A_bfs.cpp", "language": "cpp", "sha": "s1", "size": 100, "url": "https://github.com/alice/cp/blob/main/cf/1A_bfs.cpp"}
        ],
    }
    mock_fetch.return_value = BFS_CODE

    client.post("/api/platforms/github/sync", headers={"Authorization": f"Bearer {token_a}"})

    st_a = client.get("/api/platforms/github/sync-status", headers={"Authorization": f"Bearer {token_a}"}).json()
    st_b = client.get("/api/platforms/github/sync-status", headers={"Authorization": f"Bearer {token_b}"}).json()
    assert st_a["unique_problems_count"] == 1
    assert st_b["unique_problems_count"] == 0
    assert st_b["precomputed_algorithms"] == []

    sols_b = client.get("/api/platforms/github/solutions", headers={"Authorization": f"Bearer {token_b}"}).json()
    assert sols_b["solutions"] == []

    stats_b = client.get("/api/stats", headers={"Authorization": f"Bearer {token_b}"}).json()
    assert stats_b["github_solutions_count"] == 0
    assert stats_b["precomputed_algorithm_counts"] == []
