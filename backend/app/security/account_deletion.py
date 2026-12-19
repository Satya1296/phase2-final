import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.analytics.approach_analyzer import invalidate_approach_cache
from app.auth.sessions import revoke_all_user_sessions
from app.config import USERS_DATA_DIR
from app.models.github_analysis import (
    GitHubSolutionAnalysis,
    GitHubSyncStatus,
    UserAlgorithmStats,
)
from app.models.practice_plan import (
    PracticePlan,
    PracticePlanCompletion,
    PracticePlanProblem,
)
from app.models.profile import PlatformProfile
from app.models.security import AccountDeletionCleanup, RefreshTokenSession
from app.models.source_code import SubmissionSourceCode
from app.models.submission import SubmissionRecord
from app.models.sync_history import PlatformSyncCursor, SyncHistoryRecord
from app.models.topic_mastery import TopicMasterySnapshot, UserTopicMastery
from app.models.user import User
from app.vectorstore import get_chroma_store

logger = logging.getLogger(__name__)

# Complete audited inventory of all user-owned SQLite tables
USER_OWNED_TABLES_AUDIT = (
    "practice_plan_completions",
    "practice_plan_problems",
    "practice_plans",
    "topic_mastery_snapshots",
    "user_topic_masteries",
    "github_solution_analyses",
    "github_sync_statuses",
    "user_algorithm_stats",
    "sync_history",
    "platform_sync_cursors",
    "submission_source_codes",
    "submissions",
    "platform_profiles",
    "refresh_token_sessions",
    "users",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _clear_in_memory_user_caches(user_id: str) -> None:
    try:
        invalidate_approach_cache(user_id)
    except Exception:
        pass
    try:
        from app.rag.service import _USER_ANALYTICS_CACHE
        _USER_ANALYTICS_CACHE.pop(user_id, None)
    except Exception:
        pass
    try:
        from app.vectorstore.service import INDEXING_PROGRESS
        INDEXING_PROGRESS.pop(user_id, None)
    except Exception:
        pass


def _delete_user_files(user_id: str, users_data_dir: Path) -> None:
    """
    Safely delete ONLY the user-specific directory directly under `users_data_dir`.
    Verifies resolved path containment to prevent path traversal.
    """
    if not user_id or "/" in user_id or "\\" in user_id or ".." in user_id:
        raise ValueError("Unsafe user identifier for filesystem cleanup.")
    base_resolved = users_data_dir.resolve()
    target = (base_resolved / user_id).resolve()
    if target.parent != base_resolved:
        raise ValueError("Resolved user directory escapes base data directory.")
    if target.exists():
        shutil.rmtree(target)


def delete_user_account(
    user_id: str,
    db: Session,
    *,
    chroma_store: Optional[Any] = None,
    users_data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Centralized complete account erasure for `user_id`:
    1. Revokes all active refresh sessions immediately.
    2. Deletes all user-owned SQLite records across every audited table atomically.
    3. Clears user-specific in-memory caches.
    4. Creates an AccountDeletionCleanup record before external store deletion.
    5. Deletes the user's ChromaDB vectors (raising on failure — never silent).
    6. Deletes the user's local raw/processed files under USERS_DATA_DIR/{user_id}.
    7. Marks cleanup 'completed' ONLY when both ChromaDB and file cleanup succeed.
       Otherwise leaves status='pending' with last_error for safe retry/reconciliation.
    """
    target_user = db.query(User).filter(User.id == user_id).first()
    if target_user is None:
        return {
            "status": "not_found",
            "message": "Account not found.",
            "cleanup_id": None,
            "chroma_cleanup_done": False,
            "files_cleanup_done": False,
            "vectors_deleted": 0,
            "sessions_revoked": 0,
            "sql_records_deleted": {},
        }

    # 1. Immediately revoke all active sessions before deleting rows
    sessions_revoked = revoke_all_user_sessions(db, user_id, reason="account_deleted")

    # 2. Delete all user-owned SQL records in dependency-safe order inside one transaction
    deleted_counts: Dict[str, int] = {}
    try:
        plan_ids = [
            row[0]
            for row in db.query(PracticePlan.id).filter(PracticePlan.user_id == user_id).all()
        ]
        deleted_counts["practice_plan_completions"] = (
            db.query(PracticePlanCompletion)
            .filter(PracticePlanCompletion.user_id == user_id)
            .delete(synchronize_session=False)
        )
        if plan_ids:
            deleted_counts["practice_plan_problems"] = (
                db.query(PracticePlanProblem)
                .filter(PracticePlanProblem.plan_id.in_(plan_ids))
                .delete(synchronize_session=False)
            )
        else:
            deleted_counts["practice_plan_problems"] = 0

        deleted_counts["practice_plans"] = (
            db.query(PracticePlan)
            .filter(PracticePlan.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["topic_mastery_snapshots"] = (
            db.query(TopicMasterySnapshot)
            .filter(TopicMasterySnapshot.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["user_topic_masteries"] = (
            db.query(UserTopicMastery)
            .filter(UserTopicMastery.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["github_solution_analyses"] = (
            db.query(GitHubSolutionAnalysis)
            .filter(GitHubSolutionAnalysis.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["github_sync_statuses"] = (
            db.query(GitHubSyncStatus)
            .filter(GitHubSyncStatus.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["user_algorithm_stats"] = (
            db.query(UserAlgorithmStats)
            .filter(UserAlgorithmStats.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["sync_history"] = (
            db.query(SyncHistoryRecord)
            .filter(SyncHistoryRecord.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["platform_sync_cursors"] = (
            db.query(PlatformSyncCursor)
            .filter(PlatformSyncCursor.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["submission_source_codes"] = (
            db.query(SubmissionSourceCode)
            .filter(SubmissionSourceCode.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["submissions"] = (
            db.query(SubmissionRecord)
            .filter(SubmissionRecord.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["platform_profiles"] = (
            db.query(PlatformProfile)
            .filter(PlatformProfile.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["refresh_token_sessions"] = (
            db.query(RefreshTokenSession)
            .filter(RefreshTokenSession.user_id == user_id)
            .delete(synchronize_session=False)
        )
        deleted_counts["users"] = (
            db.query(User)
            .filter(User.id == user_id)
            .delete(synchronize_session=False)
        )

        cleanup_rec = AccountDeletionCleanup(
            user_id=user_id,
            status="pending",
            chroma_cleanup_done=False,
            files_cleanup_done=False,
            vectors_deleted=0,
            retry_count=0,
        )
        db.add(cleanup_rec)
        db.commit()
        db.refresh(cleanup_rec)
    except Exception:
        db.rollback()
        raise

    # 3. Clear in-memory caches for this user
    _clear_in_memory_user_caches(user_id)

    # 4. External cleanup: ChromaDB vectors + user data files
    store = chroma_store
    data_dir = users_data_dir or USERS_DATA_DIR
    errors = []

    try:
        if store is None:
            store = get_chroma_store()
        vectors_deleted = int(store.delete_user_vectors(user_id, raise_on_error=True) or 0)
        cleanup_rec.chroma_cleanup_done = True
        cleanup_rec.vectors_deleted = vectors_deleted
    except Exception as exc:
        err_msg = f"ChromaDB vector cleanup failed: {exc}"
        errors.append(err_msg)
        cleanup_rec.chroma_cleanup_done = False

    try:
        _delete_user_files(user_id, data_dir)
        cleanup_rec.files_cleanup_done = True
    except Exception as exc:
        err_msg = f"User file cleanup failed: {exc}"
        errors.append(err_msg)
        cleanup_rec.files_cleanup_done = False

    if cleanup_rec.chroma_cleanup_done and cleanup_rec.files_cleanup_done:
        cleanup_rec.status = "completed"
        cleanup_rec.last_error = None
        cleanup_rec.completed_at = _utc_now()
        final_status = "deleted"
        msg = "Your account and all stored personal data have been permanently deleted."
    else:
        cleanup_rec.status = "pending"
        cleanup_rec.last_error = "; ".join(errors)[:1000]
        final_status = "deleted_cleanup_pending"
        msg = (
            "Your account and database records have been deleted, "
            "but background vector/file cleanup is pending retry."
        )

    db.commit()
    logger.info(
        "[ACCOUNT-DELETE] Completed status=%s | user_id=%s | sql_total=%d | vectors_deleted=%d | chroma_done=%s | files_done=%s",
        final_status,
        user_id,
        sum(deleted_counts.values()),
        cleanup_rec.vectors_deleted,
        cleanup_rec.chroma_cleanup_done,
        cleanup_rec.files_cleanup_done,
    )

    return {
        "status": final_status,
        "message": msg,
        "cleanup_id": cleanup_rec.id,
        "chroma_cleanup_done": cleanup_rec.chroma_cleanup_done,
        "files_cleanup_done": cleanup_rec.files_cleanup_done,
        "vectors_deleted": cleanup_rec.vectors_deleted,
        "sessions_revoked": sessions_revoked,
        "sql_records_deleted": deleted_counts,
    }


def retry_pending_account_cleanups(
    db: Session,
    *,
    chroma_store: Optional[Any] = None,
    users_data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Idempotently retry any pending/failed AccountDeletionCleanup jobs so orphaned
    ChromaDB vectors or user files are safely removed once the store recovers.
    """
    pending = (
        db.query(AccountDeletionCleanup)
        .filter(AccountDeletionCleanup.status.in_(["pending", "failed"]))
        .all()
    )
    data_dir = users_data_dir or USERS_DATA_DIR
    store = chroma_store
    completed = 0
    still_pending = 0

    for rec in pending:
        rec.retry_count = (rec.retry_count or 0) + 1
        errors = []
        if not rec.chroma_cleanup_done:
            try:
                if store is None:
                    store = get_chroma_store()
                vec_del = int(store.delete_user_vectors(rec.user_id, raise_on_error=True) or 0)
                rec.chroma_cleanup_done = True
                rec.vectors_deleted = (rec.vectors_deleted or 0) + vec_del
            except Exception as exc:
                errors.append(f"ChromaDB cleanup failed: {exc}")

        if not rec.files_cleanup_done:
            try:
                _delete_user_files(rec.user_id, data_dir)
                rec.files_cleanup_done = True
            except Exception as exc:
                errors.append(f"File cleanup failed: {exc}")

        if rec.chroma_cleanup_done and rec.files_cleanup_done:
            rec.status = "completed"
            rec.last_error = None
            rec.completed_at = _utc_now()
            completed += 1
        else:
            rec.status = "pending"
            rec.last_error = "; ".join(errors)[:1000]
            still_pending += 1

    if pending:
        db.commit()

    return {
        "checked": len(pending),
        "completed": completed,
        "still_pending": still_pending,
    }
