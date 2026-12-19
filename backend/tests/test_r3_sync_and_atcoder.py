import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.analytics.service import get_difficulty_analytics, get_platform_analytics
from app.auth.jwt import create_access_token, hash_password
from app.collectors.atcoder import (
    ATCODER_PAGE_LIMIT,
    AtCoderAPIError,
    AtCoderCollector,
    AtCoderRateLimitError,
    AtCoderUserNotFoundError,
)
from app.db import Base, get_db
from app.main import app
from app.models.profile import PlatformProfile
from app.models.submission import SubmissionRecord
from app.models.sync_history import PlatformSyncCursor, SyncHistoryRecord
from app.models.user import User
from app.preprocessing.normalizer import normalize_atcoder_submission, normalize_atcoder_submissions
from app.rag.service import execute_rag_pipeline, get_hybrid_retrieved_submissions
from app.services.llm import LLMService
from app.sync.retry import get_retry_after_seconds, is_transient_error, run_with_retry
from app.sync.scheduler import (
    get_scheduler_status,
    shutdown_sync_scheduler,
    start_sync_scheduler,
)
from app.sync.service import (
    _get_user_platform_lock,
    run_scheduled_sync_cycle,
    sync_user_platform,
)
from app.vectorstore.chroma_client import ChromaVectorStore


@pytest.fixture()
def test_env(tmp_path):
    """Isolated SQLite DB + FastAPI TestClient per test."""
    db_file = tmp_path / "test_r3.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)
    yield client, TestingSession, tmp_path
    app.dependency_overrides.clear()
    engine.dispose()


def _create_user(db, username="r3_user", email="r3@example.com"):
    user = User(
        username=username,
        email=email,
        hashed_password=hash_password("Pass123!"),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(subject=user.id)
    return user, {"Authorization": f"Bearer {token}"}


def _fake_atcoder_raw(submissions, next_cursor=None):
    if next_cursor is None:
        next_cursor = max((s.get("epoch_second", 0) for s in submissions), default=0)
    return {
        "status": "OK",
        "handle": "demo_ac",
        "from_second": 0,
        "next_cursor": next_cursor,
        "result": submissions,
    }


SAMPLE_AC_SUBS_BATCH_1 = [
    {
        "id": 5001,
        "epoch_second": 1700000100,
        "problem_id": "abc300_a",
        "contest_id": "abc300",
        "user_id": "demo_ac",
        "language": "C++ 20 (gcc 12.2)",
        "point": 100.0,
        "length": 250,
        "result": "AC",
        "execution_time": 12,
    },
    {
        "id": 5002,
        "epoch_second": 1700000200,
        "problem_id": "abc300_b",
        "contest_id": "abc300",
        "user_id": "demo_ac",
        "language": "Python (CPython 3.11.4)",
        "point": 200.0,
        "length": 180,
        "result": "WA",
        "execution_time": 25,
    },
]

SAMPLE_AC_SUBS_BATCH_2 = [
    {
        "id": 5003,
        "epoch_second": 1700000500,
        "problem_id": "abc301_c",
        "contest_id": "abc301",
        "user_id": "demo_ac",
        "language": "C++ 20 (gcc 12.2)",
        "point": 300.0,
        "length": 410,
        "result": "AC",
        "execution_time": 34,
    },
]


# ---------------------------------------------------------------------------
# 1. Scheduler lifecycle & multi-account execution
# ---------------------------------------------------------------------------

def test_scheduler_start_and_shutdown():
    shutdown_sync_scheduler()
    started = start_sync_scheduler(interval_minutes=5, job_func=lambda: None, force=True)
    assert started is True
    st = get_scheduler_status()
    assert st["running"] is True
    assert st["interval_minutes"] == 5
    assert st["next_run_at"] is not None

    shutdown_sync_scheduler()
    st_after = get_scheduler_status()
    assert st_after["running"] is False


def test_scheduler_processes_all_linked_accounts_and_isolates_failures(test_env):
    _, SessionLocal, _ = test_env
    db = SessionLocal()
    u1, _ = _create_user(db, "alice_r3", "alice_r3@example.com")
    u2, _ = _create_user(db, "bob_r3", "bob_r3@example.com")
    u1_id, u2_id = u1.id, u2.id
    db.add_all(
        [
            PlatformProfile(user_id=u1_id, platform="codeforces", handle="alice_cf"),
            PlatformProfile(user_id=u1_id, platform="atcoder", handle="alice_ac"),
            PlatformProfile(user_id=u2_id, platform="atcoder", handle="bob_ac"),
        ]
    )
    db.commit()
    db.close()

    def _fake_fetch(platform, profile, user_id, db, last_cursor):
        if platform == "codeforces":
            raise CodeforcesAPIError_stub("CF temporary outage")
        if user_id == u1_id and platform == "atcoder":
            return _fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_1)
        if user_id == u2_id and platform == "atcoder":
            return _fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_2)
        return _fake_atcoder_raw([])

    from app.collectors.codeforces import CodeforcesAPIError as CodeforcesAPIError_stub

    with (
        patch("app.sync.service._fetch_platform_raw", side_effect=_fake_fetch),
        patch("app.sync.retry.time.sleep", return_value=None),
        patch("app.sync.service.get_chroma_store") as mock_cs,
        patch("app.sync.service.index_submission_for_user", return_value={"vectors_upserted": 1}),
    ):
        mock_cs.return_value.get_indexed_submission_ids.return_value = set()
        summary = run_scheduled_sync_cycle(session_factory=SessionLocal)

    assert summary["total_targets"] == 3
    assert summary["failed"] == 1
    assert summary["succeeded"] == 2

    check_db = SessionLocal()
    try:
        u1_ac = check_db.query(SubmissionRecord).filter_by(user_id=u1_id, platform="atcoder").count()
        u2_ac = check_db.query(SubmissionRecord).filter_by(user_id=u2_id, platform="atcoder").count()
        assert u1_ac == 2
        assert u2_ac == 1
        hist = check_db.query(SyncHistoryRecord).all()
        assert len(hist) == 3
        assert sum(1 for h in hist if h.status == "failed" and h.platform == "codeforces") == 1
        assert sum(1 for h in hist if h.status == "success" and h.platform == "atcoder") == 2
        assert all(h.trigger_type == "automatic" for h in hist)
    finally:
        check_db.close()


# ---------------------------------------------------------------------------
# 2. Retry mechanism, exponential back-off, HTTP 429 Retry-After, permanent errors
# ---------------------------------------------------------------------------

def test_retry_exponential_backoff_on_transient_errors():
    sleeps = []
    calls = {"n": 0}

    def _flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectTimeout("timeout")
        return "ok"

    result, retries = run_with_retry(
        _flaky,
        platform="atcoder",
        user_id="u1",
        max_retries=3,
        min_wait=2,
        max_wait=30,
        sleep_fn=sleeps.append,
    )
    assert result == "ok"
    assert retries == 2
    assert sleeps == [2.0, 4.0]


def test_retry_respects_http_429_retry_after():
    sleeps = []
    calls = {"n": 0}

    def _rate_limited():
        calls["n"] += 1
        if calls["n"] == 1:
            raise AtCoderRateLimitError("HTTP 429", retry_after=7.0)
        return "recovered"

    result, retries = run_with_retry(
        _rate_limited,
        platform="atcoder",
        user_id="u1",
        max_retries=3,
        min_wait=2,
        max_wait=30,
        sleep_fn=sleeps.append,
    )
    assert result == "recovered"
    assert retries == 1
    assert sleeps == [7.0]

    # Also verify httpx.HTTPStatusError Retry-After parsing
    req = httpx.Request("GET", "https://kenkoooo.com/atcoder/test")
    resp = httpx.Response(429, headers={"Retry-After": "11"}, request=req)
    http_err = httpx.HTTPStatusError("Too Many Requests", request=req, response=resp)
    assert is_transient_error(http_err) is True
    assert get_retry_after_seconds(http_err) == 11.0


def test_permanent_errors_are_not_retried():
    for exc in [
        AtCoderUserNotFoundError("no such handle"),
        ValueError("bad input"),
        httpx.HTTPStatusError(
            "Not Found",
            request=httpx.Request("GET", "https://example.com"),
            response=httpx.Response(404),
        ),
    ]:
        assert is_transient_error(exc) is False
        calls = {"n": 0}

        def _always_fail(e=exc):
            calls["n"] += 1
            raise e

        with pytest.raises(type(exc)) as caught:
            run_with_retry(
                _always_fail,
                platform="atcoder",
                user_id="u1",
                max_retries=3,
                min_wait=1,
                max_wait=5,
                sleep_fn=lambda _: None,
            )
        assert calls["n"] == 1
        assert getattr(caught.value, "retry_attempts", 0) == 0


# ---------------------------------------------------------------------------
# 3. Incremental sync, duplicate prevention (DB + ChromaDB), overlapping lock
# ---------------------------------------------------------------------------

def test_incremental_sync_and_dedup_db_and_chromadb(test_env):
    _, SessionLocal, tmp_path = test_env
    db = SessionLocal()
    user, _ = _create_user(db, "inc_user", "inc@example.com")
    db.add(PlatformProfile(user_id=user.id, platform="atcoder", handle="demo_ac"))
    db.commit()

    chroma_dir = tmp_path / "chroma_r3"
    isolated_store = ChromaVectorStore(persist_dir=str(chroma_dir), collection_name="test_r3_coll")
    seen_from_seconds = []

    def _mock_fetch(handle, from_second=0, max_pages=20, user_id=None):
        seen_from_seconds.append(from_second)
        if from_second == 0:
            return _fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_1, next_cursor=1700000200)
        if from_second == 1700000201:
            return _fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_1, next_cursor=1700000200)  # repeated payload
        return _fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_2, next_cursor=1700000500)

    def _fake_index(user_id, submission_id, db, allow_metadata_only=False):
        isolated_store.upsert_chunks(
            user_id=user_id,
            submission_id=submission_id,
            platform="atcoder",
            language="cpp",
            problem_id="abc300_a",
            problem_title="abc300_a",
            chunks=[f"AtCoder metadata-only submission {submission_id}"],
            embeddings=[[0.1, 0.2, 0.3, 0.4]],
            has_source_code=False,
        )
        return {"vectors_upserted": 1}

    with (
        patch.object(AtCoderCollector, "fetch_submissions", side_effect=_mock_fetch),
        patch("app.sync.service.get_chroma_store", return_value=isolated_store),
        patch("app.sync.service.index_submission_for_user", side_effect=_fake_index),
    ):
        r1 = sync_user_platform(user.id, "atcoder", db, trigger_type="automatic")
        r2 = sync_user_platform(user.id, "atcoder", db, trigger_type="automatic")

    assert r1["status"] == "success"
    assert r1["new_synced_count"] == 2
    assert r1["indexed_count"] == 2
    assert r2["status"] == "success"
    assert r2["new_synced_count"] == 0
    assert r2["duplicates_skipped"] == 2
    assert r2["indexed_count"] == 0
    assert seen_from_seconds == [0, 1700000201]

    # DB rows & Chroma vectors must NOT duplicate
    assert db.query(SubmissionRecord).filter_by(user_id=user.id, platform="atcoder").count() == 2
    assert isolated_store.get_indexed_submission_ids(user.id) == {"5001", "5002"}
    assert isolated_store._collection.count() == 2

    # History is append-only (2 separate records)
    hist_rows = db.query(SyncHistoryRecord).filter_by(user_id=user.id).order_by(SyncHistoryRecord.started_at.asc()).all()
    assert len(hist_rows) == 2
    assert hist_rows[0].submissions_stored == 2
    assert hist_rows[1].duplicates_skipped == 2

    # Cursor persisted
    cur = db.query(PlatformSyncCursor).filter_by(user_id=user.id, platform="atcoder").first()
    assert cur is not None and cur.last_cursor == "1700000200"

    # Non-overlapping lock skips concurrent sync
    lock = _get_user_platform_lock(user.id, "atcoder")
    assert lock.acquire(blocking=False) is True
    try:
        skipped = sync_user_platform(user.id, "atcoder", db, trigger_type="automatic")
        assert skipped["status"] == "skipped"
    finally:
        lock.release()
    db.close()


# ---------------------------------------------------------------------------
# 4. Sync History API + User Isolation + Failed Run Persistence
# ---------------------------------------------------------------------------

def test_sync_history_api_isolation_and_failed_runs(test_env):
    client, SessionLocal, _ = test_env
    db = SessionLocal()
    u1, h1 = _create_user(db, "hist_u1", "h1@example.com")
    u2, h2 = _create_user(db, "hist_u2", "h2@example.com")
    db.add(PlatformProfile(user_id=u1.id, platform="atcoder", handle="demo_u1"))
    db.commit()

    # Record a failed sync via shared service
    with (
        patch.object(AtCoderCollector, "fetch_submissions", side_effect=AtCoderAPIError("503 down")),
        patch("app.sync.retry.time.sleep", return_value=None),
    ):
        fail_res = sync_user_platform(u1.id, "atcoder", db, trigger_type="automatic")

    assert fail_res["status"] == "failed"
    assert fail_res["retry_attempts"] == 2  # 3 total attempts -> 2 retries
    sync_id = fail_res["sync_id"]
    db.close()

    # User 1 sees own record
    res_list_u1 = client.get("/api/sync/history?platform=atcoder", headers=h1)
    assert res_list_u1.status_code == 200
    body = res_list_u1.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == sync_id
    assert body["items"][0]["status"] == "failed"
    assert body["items"][0]["retry_attempts"] == 2
    assert "503 down" in body["items"][0]["error_message"]

    res_detail_u1 = client.get(f"/api/sync/history/{sync_id}", headers=h1)
    assert res_detail_u1.status_code == 200

    res_status_u1 = client.get("/api/sync/status", headers=h1)
    assert res_status_u1.status_code == 200
    assert "scheduler" in res_status_u1.json()
    assert len(res_status_u1.json()["platforms"]) == 1

    # User 2 CANNOT see User 1's sync history
    res_list_u2 = client.get("/api/sync/history", headers=h2)
    assert res_list_u2.status_code == 200
    assert res_list_u2.json()["total"] == 0

    res_detail_u2 = client.get(f"/api/sync/history/{sync_id}", headers=h2)
    assert res_detail_u2.status_code == 404


# ---------------------------------------------------------------------------
# 5. AtCoder Collector, Normalization, Pagination & Endpoints
# ---------------------------------------------------------------------------

def test_atcoder_handle_validation_and_normalization():
    col = AtCoderCollector()
    assert col.validate_handle("tourist") == "tourist"
    assert col.validate_handle("rng_58") == "rng_58"
    with pytest.raises(AtCoderUserNotFoundError):
        col.validate_handle("")
    with pytest.raises(AtCoderUserNotFoundError):
        col.validate_handle("bad handle!")

    sub = normalize_atcoder_submission(SAMPLE_AC_SUBS_BATCH_1[0], user_id="u1")
    assert sub.platform == "atcoder"
    assert sub.submission_id == "5001"
    assert sub.problem_id == "abc300_a"
    assert sub.verdict == "ACCEPTED"
    assert sub.language == "cpp"
    assert sub.problem_url == "https://atcoder.jp/contests/abc300/tasks/abc300_a"
    assert sub.submission_url == "https://atcoder.jp/contests/abc300/submissions/5001"
    assert sub.code_source == "api_metadata"
    assert sub.tags == []  # No fabricated tags
    assert sub.difficulty is None  # No fabricated rating

    norm_list = normalize_atcoder_submissions(_fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_1), user_id="u1")
    assert len(norm_list) == 2
    assert norm_list[1].verdict == "WRONG_ANSWER"
    assert norm_list[1].language == "python"


def test_atcoder_collector_incremental_pagination():
    col = AtCoderCollector()
    page1 = [
        {
            "id": i,
            "epoch_second": 1000 + i,
            "problem_id": f"abc100_{i}",
            "contest_id": "abc100",
            "result": "AC",
            "language": "C++",
        }
        for i in range(ATCODER_PAGE_LIMIT)
    ]
    page2 = [
        {
            "id": 9999,
            "epoch_second": 2000,
            "problem_id": "abc101_a",
            "contest_id": "abc101",
            "result": "AC",
            "language": "C++",
        }
    ]
    seen_params = []

    def _fake_get(url, params=None, headers=None):
        seen_params.append(dict(params))
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = page1 if len(seen_params) == 1 else page2
        return mock_resp

    with patch("app.collectors.atcoder.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = _fake_get
        out = col.fetch_submissions("demo_ac", from_second=500, max_pages=5)

    assert len(seen_params) == 2
    assert seen_params[0]["from_second"] == 500
    assert seen_params[1]["from_second"] == 1000 + (ATCODER_PAGE_LIMIT - 1) + 1
    assert len(out["result"]) == ATCODER_PAGE_LIMIT + 1
    assert out["next_cursor"] == 2000


def test_atcoder_connect_status_sync_and_analytics_endpoints(test_env):
    client, SessionLocal, _ = test_env
    db = SessionLocal()
    user, headers = _create_user(db, "ac_ep_user", "ac_ep@example.com")
    db.close()

    with (
        patch.object(AtCoderCollector, "fetch_submissions", return_value=_fake_atcoder_raw(SAMPLE_AC_SUBS_BATCH_1)),
        patch("app.sync.service.get_chroma_store") as mock_cs,
        patch("app.sync.service.index_submission_for_user", return_value={"vectors_upserted": 1}),
    ):
        mock_cs.return_value.get_indexed_submission_ids.return_value = set()
        r_conn = client.post("/api/platforms/atcoder/connect", json={"handle": "demo_ac"}, headers=headers)
        assert r_conn.status_code == 200
        assert r_conn.json()["platform"] == "atcoder"

        r_st = client.get("/api/platforms/atcoder/status", headers=headers)
        assert r_st.status_code == 200
        assert r_st.json()["handle"] == "demo_ac"

        r_sync = client.post("/api/platforms/atcoder/sync", headers=headers)
        assert r_sync.status_code == 200
        assert r_sync.json()["new_synced_count"] == 2

    # /api/stats includes atcoder_count
    stats = client.get("/api/stats", headers=headers).json()
    assert stats["atcoder_count"] == 2

    # /api/submissions?platform=atcoder returns only AtCoder records
    subs = client.get("/api/submissions?platform=atcoder", headers=headers).json()
    assert len(subs) == 2
    assert all(s["platform"] == "atcoder" for s in subs)

    # Analytics includes AtCoder without mixing ratings
    db = SessionLocal()
    try:
        plat_analytics = get_platform_analytics(user.id, db)
        ac_row = next(p for p in plat_analytics["platforms"] if p["platform"] == "atcoder")
        assert ac_row["connected"] is True
        assert ac_row["total_submissions"] == 2
        assert ac_row["unique_problems_solved"] == 1
        assert ac_row["platform_rating_value"] is None

        diff_analytics = get_difficulty_analytics(user.id, db)
        assert any(o["platform"] == "atcoder" for o in diff_analytics["other_platforms"])
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. RAG Retrieval & Chat Answers Using Actual AtCoder Evidence
# ---------------------------------------------------------------------------

def test_rag_retrieval_and_chat_for_atcoder(test_env):
    _, SessionLocal, _ = test_env
    db = SessionLocal()
    u1, _ = _create_user(db, "rag_ac_u1", "rag_ac_u1@example.com")
    u2, _ = _create_user(db, "rag_ac_u2", "rag_ac_u2@example.com")

    # u1 has AtCoder + Codeforces; u2 has NO AtCoder
    db.add_all(
        [
            SubmissionRecord(
                id=f"{u1.id}_atcoder_5001",
                user_id=u1.id,
                platform="atcoder",
                problem_id="abc300_a",
                problem_title="abc300_a",
                problem_url="https://atcoder.jp/contests/abc300/tasks/abc300_a",
                submission_id="5001",
                language="cpp",
                verdict="ACCEPTED",
                tags=[],
                submitted_at="2023-11-14T22:15:00Z",
                code="// Metadata only",
                code_source="api_metadata",
            ),
            SubmissionRecord(
                id=f"{u1.id}_codeforces_9001",
                user_id=u1.id,
                platform="codeforces",
                problem_id="1000A",
                problem_title="CF Sample",
                problem_url="https://codeforces.com/problemset/problem/1000/A",
                submission_id="9001",
                language="cpp",
                verdict="ACCEPTED",
                tags=["greedy"],
                submitted_at="2023-11-14T22:15:00Z",
                code="// Metadata only",
                code_source="api_metadata",
            ),
        ]
    )
    db.commit()

    with patch("app.rag.service.search_user_knowledge", return_value={"results": []}):
        # Scoped strictly to AtCoder
        ac_cands = get_hybrid_retrieved_submissions(
            user_id=u1.id,
            query="Show my AtCoder submissions.",
            intent="DIRECT",
            db=db,
            top_k=10,
        )
        assert len(ac_cands) == 1
        assert ac_cands[0]["platform"] == "atcoder"
        assert ac_cands[0]["submission_id"] == "5001"

        # Chat answer for u1 grounded in real AtCoder submission
        mock_llm = LLMService(provider="mock")
        with patch.object(
            mock_llm,
            "generate_response",
            return_value="Your accepted AtCoder submission is 5001 for abc300_a (metadata-only).",
        ):
            res_u1 = execute_rag_pipeline(
                user_id=u1.id,
                query="What are my accepted AtCoder problems?",
                db=db,
                llm_service=mock_llm,
                use_reranker=False,
            )
        assert res_u1["has_relevant_context"] is True
        assert any(s["platform"] == "atcoder" for s in res_u1["sources"])
        assert res_u1["citation_check"]["passed"] is True

        # Chat answer for u2 honestly reports no AtCoder submissions
        res_u2 = execute_rag_pipeline(
            user_id=u2.id,
            query="Show my AtCoder submissions.",
            db=db,
            llm_service=mock_llm,
            use_reranker=False,
        )
        assert res_u2["has_relevant_context"] is False
        assert "do not have any synced atcoder submissions" in res_u2["answer"].lower()
        assert res_u2["citation_check"]["passed"] is True

    db.close()
