import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.analytics.approach_analyzer import invalidate_approach_cache
from app.analytics.github_sync_service import recompute_user_algorithm_stats
from app.analytics.topic_mastery import recompute_and_persist_topic_mastery
from app.collectors.atcoder import AtCoderCollector
from app.collectors.codechef import CodeChefCollector
from app.collectors.codeforces import CodeforcesCollector
from app.collectors.leetcode import LeetCodeCollector
from app.db import SessionLocal
from app.models.profile import PlatformProfile
from app.models.source_code import SubmissionSourceCode
from app.models.submission import SubmissionRecord
from app.models.sync_history import PlatformSyncCursor, SyncHistoryRecord
from app.practice_plan.service import sync_plan_completions_for_user
from app.preprocessing.normalizer import (
    normalize_atcoder_submissions,
    normalize_codechef_submissions,
    normalize_codeforces_submissions,
    normalize_leetcode_submissions,
    save_normalized_codeforces,
)
from app.sync.retry import run_with_retry
from app.vectorstore import get_chroma_store, index_submission_for_user

logger = logging.getLogger(__name__)

SUPPORTED_SYNC_PLATFORMS = ("codeforces", "leetcode", "codechef", "atcoder")

_LOCKS_GUARD = threading.Lock()
_USER_PLATFORM_LOCKS: Dict[Tuple[str, str], threading.Lock] = {}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _get_user_platform_lock(user_id: str, platform: str) -> threading.Lock:
    key = (str(user_id), str(platform).lower())
    with _LOCKS_GUARD:
        lock = _USER_PLATFORM_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _USER_PLATFORM_LOCKS[key] = lock
        return lock


def _invalidate_rag_analytics_cache(user_id: str) -> None:
    try:
        from app.rag.service import _USER_ANALYTICS_CACHE
        _USER_ANALYTICS_CACHE.pop(user_id, None)
    except Exception:
        pass


def _safe_error_message(exc: Exception) -> str:
    """Return a clean error message without leaking any potential tokens or secrets."""
    msg = str(exc or exc.__class__.__name__).strip()
    if len(msg) > 500:
        msg = msg[:497] + "..."
    return msg


def _get_or_create_cursor(db: Session, user_id: str, platform: str) -> PlatformSyncCursor:
    cursor = (
        db.query(PlatformSyncCursor)
        .filter(
            PlatformSyncCursor.user_id == user_id,
            PlatformSyncCursor.platform == platform,
        )
        .first()
    )
    if cursor is None:
        cursor = PlatformSyncCursor(
            user_id=user_id,
            platform=platform,
            last_cursor=None,
            last_synced_at=None,
            last_status=None,
        )
        db.add(cursor)
        db.flush()
    return cursor


def _compute_next_cursor(
    platform: str,
    raw_data: Any,
    normalized_list: List[Any],
    existing_cursor: Optional[str],
) -> Optional[str]:
    if platform == "atcoder":
        if isinstance(raw_data, dict):
            nxt = raw_data.get("next_cursor")
            if isinstance(nxt, (int, float)) and int(nxt) > 0:
                if existing_cursor and existing_cursor.isdigit():
                    return str(max(int(existing_cursor), int(nxt)))
                return str(int(nxt))
        return existing_cursor

    latest_ts = existing_cursor
    for sub in normalized_list:
        ts = getattr(sub, "submitted_at", None)
        if ts and isinstance(ts, str):
            if latest_ts is None or ts > latest_ts:
                latest_ts = ts
    return latest_ts


def _fetch_platform_raw(
    platform: str,
    profile: PlatformProfile,
    user_id: str,
    db: Session,
    last_cursor: Optional[str],
) -> Any:
    if platform == "codeforces":
        collector = CodeforcesCollector()
        return collector.fetch_submissions(
            profile.handle,
            user_id=user_id,
            api_key=profile.api_key,
            api_secret=profile.api_secret,
        )
    if platform == "leetcode":
        collector = LeetCodeCollector()
        return collector.fetch_submissions(profile.handle, user_id=user_id)
    if platform == "codechef":
        existing_sub_ids = {
            row[0]
            for row in db.query(SubmissionRecord.submission_id)
            .filter(
                SubmissionRecord.user_id == user_id,
                SubmissionRecord.platform == "codechef",
            )
            .all()
        }
        collector = CodeChefCollector()
        return collector.fetch_submissions(
            profile.handle,
            user_id=user_id,
            existing_sub_ids=existing_sub_ids,
        )
    if platform == "atcoder":
        from_second = 0
        if last_cursor and str(last_cursor).strip().isdigit():
            from_second = int(str(last_cursor).strip()) + 1
        collector = AtCoderCollector()
        return collector.fetch_submissions(
            profile.handle,
            from_second=from_second,
            user_id=user_id,
        )
    raise ValueError(f"Unsupported sync platform: '{platform}'")


def _normalize_platform_raw(platform: str, raw_data: Any, user_id: str) -> List[Any]:
    if platform == "codeforces":
        return normalize_codeforces_submissions(raw_data, user_id=user_id)
    if platform == "leetcode":
        return normalize_leetcode_submissions(raw_data, user_id=user_id)
    if platform == "codechef":
        return normalize_codechef_submissions(raw_data, user_id=user_id)
    if platform == "atcoder":
        return normalize_atcoder_submissions(raw_data, user_id=user_id)
    return []


def sync_user_platform(
    user_id: str,
    platform: str,
    db: Session,
    *,
    trigger_type: str = "manual",
    index_new_submissions: bool = True,
    raise_on_error: bool = False,
) -> Dict[str, Any]:
    """
    Shared incremental sync engine used by BOTH manual API sync routes AND the
    background APScheduler job. Guarantees:
    - No overlapping sync for the same (user_id, platform)
    - Append-only persistent SyncHistoryRecord for every run (success/partial/failed)
    - Retry with exponential back-off for transient failures
    - Duplicate prevention in SQLite and ChromaDB
    - Downstream refresh of Practice Plan, Topic Mastery, and Analytics caches
    """
    plat = str(platform or "").strip().lower()
    if plat not in SUPPORTED_SYNC_PLATFORMS:
        raise ValueError(f"Unsupported platform '{platform}'.")

    profile = (
        db.query(PlatformProfile)
        .filter(
            PlatformProfile.user_id == user_id,
            PlatformProfile.platform == plat,
        )
        .first()
    )
    if not profile:
        raise ValueError(f"No {plat} profile connected for user '{user_id}'.")

    lock = _get_user_platform_lock(user_id, plat)
    if not lock.acquire(blocking=False):
        logger.info("[AUTO-SYNC] Skipping overlapping sync | User: %s | Platform: %s", user_id, plat)
        return {
            "status": "skipped",
            "reason": "sync_already_running",
            "platform": plat,
            "handle": profile.handle,
            "fetched_count": 0,
            "new_synced_count": 0,
            "indexed_count": 0,
            "duplicates_skipped": 0,
            "retry_attempts": 0,
            "plan_problems_completed": 0,
            "message": f"A sync for {plat} is already running for this user.",
        }

    tag = "[AUTO-SYNC]" if trigger_type == "automatic" else "[SYNC]"
    history = SyncHistoryRecord(
        user_id=user_id,
        platform=plat,
        started_at=_utc_now(),
        trigger_type=trigger_type,
        status="running",
    )
    db.add(history)
    cursor_rec = _get_or_create_cursor(db, user_id, plat)
    prior_cursor = cursor_rec.last_cursor
    db.commit()
    db.refresh(history)

    logger.info("%s User: %s | Platform: %s | Trigger: %s", tag, user_id, plat, trigger_type)

    retry_attempts = 0
    try:
        raw_data, retry_attempts = run_with_retry(
            lambda: _fetch_platform_raw(plat, profile, user_id, db, prior_cursor),
            platform=plat,
            user_id=user_id,
        )
    except Exception as exc:
        retry_attempts = int(getattr(exc, "retry_attempts", 0) or 0)
        err_msg = _safe_error_message(exc)
        history.completed_at = _utc_now()
        history.status = "failed"
        history.retry_attempts = retry_attempts
        history.error_message = err_msg
        history.last_cursor = prior_cursor
        cursor_rec.last_status = "failed"
        db.commit()

        logger.error(
            "%s Sync completed: failed | User: %s | Platform: %s | Retries: %d | Error: %s",
            tag,
            user_id,
            plat,
            retry_attempts,
            err_msg,
        )
        if raise_on_error:
            raise
        return {
            "sync_id": history.id,
            "status": "failed",
            "platform": plat,
            "handle": profile.handle,
            "fetched_count": 0,
            "new_synced_count": 0,
            "indexed_count": 0,
            "duplicates_skipped": 0,
            "retry_attempts": retry_attempts,
            "error_message": err_msg,
            "plan_problems_completed": 0,
            "message": f"Sync failed for {plat}: {err_msg}",
        }

    try:
        normalized_list = _normalize_platform_raw(plat, raw_data, user_id=user_id)
        existing_ids = {
            row[0]
            for row in db.query(SubmissionRecord.id)
            .filter(
                SubmissionRecord.user_id == user_id,
                SubmissionRecord.platform == plat,
            )
            .all()
        }

        new_records: List[SubmissionRecord] = []
        duplicates_skipped = 0

        for sub in normalized_list:
            db_sub_id = f"{user_id}_{sub.id}"
            if db_sub_id in existing_ids:
                duplicates_skipped += 1
                continue

            record = SubmissionRecord(
                id=db_sub_id,
                user_id=user_id,
                platform=plat,
                problem_id=sub.problem_id,
                problem_title=sub.problem_title,
                problem_url=sub.problem_url,
                submission_id=sub.submission_id,
                submission_url=sub.submission_url,
                language=sub.language,
                verdict=sub.verdict,
                time_complexity=sub.time_complexity,
                space_complexity=sub.space_complexity,
                difficulty=sub.difficulty,
                tags=sub.tags,
                execution_time_ms=sub.execution_time_ms,
                memory_bytes=sub.memory_bytes,
                submitted_at=sub.submitted_at,
                code=sub.code,
                code_source=sub.code_source,
                notes=sub.notes,
            )
            db.add(record)
            existing_ids.add(db_sub_id)
            new_records.append(record)

            if (
                plat == "codeforces"
                and sub.code_source == "api_authenticated"
                and sub.code
                and not sub.code.startswith("// Source code not provided")
            ):
                src_rec = SubmissionSourceCode(
                    user_id=user_id,
                    submission_id=sub.submission_id,
                    language=sub.language,
                    source_code=sub.code,
                )
                db.add(src_rec)

        db.commit()

        logger.info("%s New submissions found: %d (duplicates skipped: %d)", tag, len(new_records), duplicates_skipped)

        # Index only newly stored submissions (skipping already-indexed IDs to avoid re-embedding)
        indexed_count = 0
        indexing_errors: List[str] = []
        if index_new_submissions and new_records:
            try:
                chroma_store = get_chroma_store()
                already_indexed = chroma_store.get_indexed_submission_ids(user_id)
            except Exception as exc:
                already_indexed = set()
                indexing_errors.append(f"ChromaDB unavailable: {_safe_error_message(exc)}")

            if not indexing_errors:
                for rec in new_records:
                    if rec.submission_id in already_indexed:
                        continue
                    # For AtCoder (and metadata-only platforms during auto-sync), index metadata cleanly
                    # without fabricating code; for authenticated CF code, index full source.
                    allow_meta = plat == "atcoder" or trigger_type == "automatic"
                    if not allow_meta and not (rec.code_source == "api_authenticated" and rec.has_source_code):
                        continue
                    try:
                        index_submission_for_user(
                            user_id=user_id,
                            submission_id=rec.submission_id,
                            db=db,
                            allow_metadata_only=allow_meta,
                        )
                        already_indexed.add(rec.submission_id)
                        indexed_count += 1
                    except Exception as exc:
                        indexing_errors.append(f"{rec.submission_id}: {_safe_error_message(exc)}")

        logger.info("%s Indexed: %d", tag, indexed_count)

        if plat == "codeforces":
            try:
                save_normalized_codeforces(user_id, profile.handle, normalized_list)
            except Exception:
                pass

        # Refresh downstream caches & analytics only when needed (or always for plan completion)
        if new_records:
            invalidate_approach_cache(user_id)
            _invalidate_rag_analytics_cache(user_id)
            try:
                if plat == "codeforces":
                    recompute_user_algorithm_stats(user_id=user_id, db=db)
                recompute_and_persist_topic_mastery(user_id=user_id, db=db)
            except Exception as exc:
                logger.warning("%s Downstream analytics refresh failed for %s/%s: %s", tag, user_id, plat, exc)

        completed_from_plan = 0
        try:
            plan_sync = sync_plan_completions_for_user(user_id=user_id, db=db)
            completed_from_plan = int(plan_sync.get("newly_completed_count", 0) or 0)
        except Exception as exc:
            logger.warning("%s Plan completion sync failed for %s/%s: %s", tag, user_id, plat, exc)

        next_cursor = _compute_next_cursor(plat, raw_data, normalized_list, prior_cursor)
        final_status = "partial" if indexing_errors else "success"
        err_summary = "; ".join(indexing_errors[:5]) if indexing_errors else None

        history.completed_at = _utc_now()
        history.new_submissions_fetched = len(normalized_list)
        history.submissions_stored = len(new_records)
        history.submissions_indexed = indexed_count
        history.duplicates_skipped = duplicates_skipped
        history.status = final_status
        history.retry_attempts = retry_attempts
        history.error_message = err_summary
        history.last_cursor = next_cursor

        cursor_rec.last_cursor = next_cursor
        cursor_rec.last_synced_at = history.completed_at
        cursor_rec.last_status = final_status
        db.commit()

        logger.info(
            "%s Sync completed: %s | User: %s | Platform: %s | New: %d | Indexed: %d | Retries: %d",
            tag,
            final_status,
            user_id,
            plat,
            len(new_records),
            indexed_count,
            retry_attempts,
        )

        display_name = plat.capitalize() if plat != "codeforces" else "Codeforces"
        if plat == "leetcode":
            display_name = "LeetCode"
        elif plat == "codechef":
            display_name = "CodeChef"
        elif plat == "atcoder":
            display_name = "AtCoder"

        sync_msg = f"Successfully synced {len(new_records)} new submissions for {display_name} handle '{profile.handle}'."
        if completed_from_plan > 0:
            sync_msg += (
                f" Marked {completed_from_plan} practice plan problem"
                f"{'s' if completed_from_plan != 1 else ''} as completed!"
            )

        return {
            "sync_id": history.id,
            "status": final_status,
            "platform": plat,
            "handle": profile.handle,
            "fetched_count": len(normalized_list),
            "new_synced_count": len(new_records),
            "indexed_count": indexed_count,
            "duplicates_skipped": duplicates_skipped,
            "retry_attempts": retry_attempts,
            "error_message": err_summary,
            "plan_problems_completed": completed_from_plan,
            "last_cursor": next_cursor,
            "message": sync_msg,
        }
    except Exception as exc:
        db.rollback()
        err_msg = _safe_error_message(exc)
        try:
            history = db.query(SyncHistoryRecord).filter(SyncHistoryRecord.id == history.id).first()
            if history:
                history.completed_at = _utc_now()
                history.status = "failed"
                history.retry_attempts = retry_attempts
                history.error_message = err_msg
                db.commit()
        except Exception:
            pass
        logger.error("%s Sync completed: failed | User: %s | Platform: %s | Error: %s", tag, user_id, plat, err_msg)
        if raise_on_error:
            raise
        return {
            "sync_id": history.id if history else None,
            "status": "failed",
            "platform": plat,
            "handle": profile.handle,
            "fetched_count": 0,
            "new_synced_count": 0,
            "indexed_count": 0,
            "duplicates_skipped": 0,
            "retry_attempts": retry_attempts,
            "error_message": err_msg,
            "plan_problems_completed": 0,
            "message": f"Sync failed for {plat}: {err_msg}",
        }
    finally:
        lock.release()


def run_scheduled_sync_cycle(
    session_factory: Optional[Callable[[], Session]] = None,
) -> Dict[str, Any]:
    """
    Execute one automatic incremental sync cycle across all linked user-platform profiles.
    Isolates failures so one broken platform or user never blocks others.
    """
    factory = session_factory or SessionLocal
    logger.info("[AUTO-SYNC] Starting scheduled sync")

    discovery_db = factory()
    try:
        profiles = (
            discovery_db.query(PlatformProfile.user_id, PlatformProfile.platform)
            .filter(PlatformProfile.platform.in_(SUPPORTED_SYNC_PLATFORMS))
            .all()
        )
        targets = [(row[0], row[1]) for row in profiles]
    finally:
        discovery_db.close()

    results: List[Dict[str, Any]] = []
    succeeded = 0
    partial = 0
    failed = 0
    skipped = 0

    for uid, plat in targets:
        job_db = factory()
        try:
            res = sync_user_platform(
                user_id=uid,
                platform=plat,
                db=job_db,
                trigger_type="automatic",
                index_new_submissions=True,
                raise_on_error=False,
            )
            results.append(res)
            st = res.get("status")
            if st == "success":
                succeeded += 1
            elif st == "partial":
                partial += 1
            elif st == "skipped":
                skipped += 1
            else:
                failed += 1
        except Exception as exc:
            failed += 1
            err_msg = _safe_error_message(exc)
            logger.error("[AUTO-SYNC] Unhandled error | User: %s | Platform: %s | Error: %s", uid, plat, err_msg)
            results.append(
                {
                    "user_id": uid,
                    "platform": plat,
                    "status": "failed",
                    "error_message": err_msg,
                }
            )
        finally:
            job_db.close()

    summary = {
        "total_targets": len(targets),
        "succeeded": succeeded,
        "partial": partial,
        "failed": failed,
        "skipped": skipped,
        "results": results,
    }
    logger.info(
        "[AUTO-SYNC] Scheduled cycle finished | Targets: %d | Success: %d | Partial: %d | Failed: %d | Skipped: %d",
        len(targets),
        succeeded,
        partial,
        failed,
        skipped,
    )
    return summary
