"""
Repeatable, SAFE account-deletion verification script.
Runs strictly inside an isolated temporary SQLite database and temporary ChromaDB
directory — NEVER touches real user accounts or production data.
"""
import shutil
import sys
import tempfile
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.auth.jwt import hash_password
from app.auth.sessions import issue_refresh_session
from app.db import Base
from app.models.github_analysis import GitHubSolutionAnalysis, GitHubSyncStatus, UserAlgorithmStats
from app.models.practice_plan import PracticePlan, PracticePlanCompletion, PracticePlanProblem
from app.models.profile import PlatformProfile
from app.models.security import RefreshTokenSession
from app.models.source_code import SubmissionSourceCode
from app.models.submission import SubmissionRecord
from app.models.sync_history import PlatformSyncCursor, SyncHistoryRecord
from app.models.topic_mastery import TopicMasterySnapshot, UserTopicMastery
from app.models.user import User
from app.security.account_deletion import delete_user_account
from app.vectorstore.chroma_client import ChromaVectorStore


def _count_user_records(db, user_id):
    plan_ids = [r[0] for r in db.query(PracticePlan.id).filter_by(user_id=user_id).all()]
    return {
        "users": db.query(User).filter_by(id=user_id).count(),
        "platform_profiles": db.query(PlatformProfile).filter_by(user_id=user_id).count(),
        "submissions": db.query(SubmissionRecord).filter_by(user_id=user_id).count(),
        "submission_source_codes": db.query(SubmissionSourceCode).filter_by(user_id=user_id).count(),
        "sync_history": db.query(SyncHistoryRecord).filter_by(user_id=user_id).count(),
        "platform_sync_cursors": db.query(PlatformSyncCursor).filter_by(user_id=user_id).count(),
        "github_solution_analyses": db.query(GitHubSolutionAnalysis).filter_by(user_id=user_id).count(),
        "github_sync_statuses": db.query(GitHubSyncStatus).filter_by(user_id=user_id).count(),
        "user_algorithm_stats": db.query(UserAlgorithmStats).filter_by(user_id=user_id).count(),
        "user_topic_masteries": db.query(UserTopicMastery).filter_by(user_id=user_id).count(),
        "topic_mastery_snapshots": db.query(TopicMasterySnapshot).filter_by(user_id=user_id).count(),
        "practice_plans": len(plan_ids),
        "practice_plan_problems": db.query(PracticePlanProblem).filter(PracticePlanProblem.plan_id.in_(plan_ids)).count() if plan_ids else 0,
        "practice_plan_completions": db.query(PracticePlanCompletion).filter_by(user_id=user_id).count(),
        "refresh_token_sessions": db.query(RefreshTokenSession).filter_by(user_id=user_id).count(),
    }


def _seed_demo(db, user_id, store, users_dir, label):
    db.add(PlatformProfile(user_id=user_id, platform="codeforces", handle=f"cf_{label}"))
    sub = SubmissionRecord(
        id=f"{user_id}_sub_{label}",
        user_id=user_id,
        platform="codeforces",
        problem_id=f"100{label.upper()}",
        problem_title=f"Demo {label}",
        problem_url="https://codeforces.com/",
        submission_id=f"s_{label}",
        language="cpp",
        verdict="ACCEPTED",
        tags=["dp"],
        submitted_at="2026-09-01T10:00:00Z",
        code=f"// demo {label}",
        code_source="user_upload",
    )
    db.add(sub)
    db.add(SubmissionSourceCode(user_id=user_id, submission_id=sub.submission_id, language="cpp", source_code="int main(){}"))
    db.add(SyncHistoryRecord(user_id=user_id, platform="codeforces", status="success", trigger_type="manual"))
    db.add(PlatformSyncCursor(user_id=user_id, platform="codeforces", last_cursor="2026-09-01T10:00:00Z"))
    db.add(UserTopicMastery(user_id=user_id, tag="dp", display_name="Dynamic Programming", mastery_score=70.0))
    db.commit()
    issue_refresh_session(db, user_id, device_info="verify-script")
    store.upsert_chunks(
        user_id=user_id,
        submission_id=sub.submission_id,
        platform="codeforces",
        language="cpp",
        problem_id=sub.problem_id,
        problem_title=sub.problem_title,
        chunks=[f"demo vector {label}"],
        embeddings=[[0.1, 0.2, 0.3, 0.4]],
        has_source_code=True,
    )
    d = users_dir / user_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "cache.json").write_text("{}", encoding="utf-8")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="coderecall_del_verify_"))
    try:
        engine = create_engine(f"sqlite:///{tmp / 'demo.db'}", connect_args={"check_same_thread": False})
        SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
        Base.metadata.create_all(bind=engine)
        store = ChromaVectorStore(persist_dir=str(tmp / "chroma"), collection_name="verify_del")
        users_dir = tmp / "users"

        db = SessionLocal()
        demo = User(email="demo_delete@example.com", username="demo_delete", hashed_password=hash_password("DemoPass123"))
        bystander = User(email="keep_me@example.com", username="keep_me", hashed_password=hash_password("KeepPass123"))
        db.add_all([demo, bystander])
        db.commit()
        db.refresh(demo)
        db.refresh(bystander)

        demo_id = demo.id
        bystander_id = bystander.id

        _seed_demo(db, demo_id, store, users_dir, "a")
        _seed_demo(db, bystander_id, store, users_dir, "b")

        before_sql = _count_user_records(db, demo_id)
        before_vecs = len(store.get_indexed_submission_ids(demo_id))
        print(f"[BEFORE] Demo SQL total={sum(before_sql.values())} | Chroma vectors={before_vecs}")

        res = delete_user_account(demo_id, db, chroma_store=store, users_data_dir=users_dir)

        after_sql = _count_user_records(db, demo_id)
        after_vecs = len(store.get_indexed_submission_ids(demo_id))
        bystander_sql = _count_user_records(db, bystander_id)
        bystander_vecs = len(store.get_indexed_submission_ids(bystander_id))

        checks = {
            "deletion_status_ok": res["status"] == "deleted",
            "demo_sql_empty": sum(after_sql.values()) == 0,
            "demo_vectors_empty": after_vecs == 0,
            "demo_files_removed": not (users_dir / demo_id).exists(),
            "bystander_sql_intact": bystander_sql["users"] == 1 and bystander_sql["submissions"] == 1,
            "bystander_vectors_intact": bystander_vecs == 1,
        }

        for name, ok in checks.items():
            print(f"[{'PASS' if ok else 'FAIL'}] {name}")

        db.close()
        engine.dispose()
        if not all(checks.values()):
            sys.exit(1)
        print("RESULT: ALL ACCOUNT DELETION CHECKS PASSED")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
