import logging
import os
import threading
from typing import Any, Callable, Dict, Optional

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import SYNC_INTERVAL_MINUTES, SYNC_SCHEDULER_ENABLED
from app.sync.service import run_scheduled_sync_cycle

logger = logging.getLogger(__name__)

_SCHEDULER_LOCK = threading.Lock()
_scheduler: Optional[BackgroundScheduler] = None
_active_interval_minutes: int = SYNC_INTERVAL_MINUTES

SYNC_JOB_ID = "auto_incremental_sync"


def start_sync_scheduler(
    *,
    interval_minutes: Optional[int] = None,
    job_func: Optional[Callable[[], Any]] = None,
    force: bool = False,
) -> bool:
    """
    Start the APScheduler background incremental sync scheduler.
    Automatically skipped under pytest unless `force=True` is explicitly supplied.
    """
    global _scheduler, _active_interval_minutes

    if not force:
        if not SYNC_SCHEDULER_ENABLED:
            logger.info("[AUTO-SYNC] Scheduler disabled via SYNC_SCHEDULER_ENABLED=false.")
            return False
        if os.getenv("PYTEST_CURRENT_TEST"):
            logger.info("[AUTO-SYNC] Scheduler skipped under pytest.")
            return False

    minutes = max(1, int(interval_minutes if interval_minutes is not None else SYNC_INTERVAL_MINUTES))
    target_fn = job_func or run_scheduled_sync_cycle

    with _SCHEDULER_LOCK:
        if _scheduler is not None and _scheduler.running:
            return True

        scheduler = BackgroundScheduler(daemon=True)
        scheduler.add_job(
            target_fn,
            trigger="interval",
            minutes=minutes,
            id=SYNC_JOB_ID,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        _scheduler = scheduler
        _active_interval_minutes = minutes
        logger.info("[AUTO-SYNC] Background scheduler started (interval=%d min).", minutes)
        return True


def shutdown_sync_scheduler() -> None:
    """Gracefully shut down the APScheduler background sync scheduler."""
    global _scheduler
    with _SCHEDULER_LOCK:
        if _scheduler is not None:
            try:
                if _scheduler.running:
                    _scheduler.shutdown(wait=False)
                logger.info("[AUTO-SYNC] Background scheduler stopped cleanly.")
            except Exception as exc:
                logger.warning("[AUTO-SYNC] Error shutting down scheduler: %s", exc)
            finally:
                _scheduler = None


def get_scheduler_status() -> Dict[str, Any]:
    """Return current scheduler state and next scheduled run timestamp."""
    with _SCHEDULER_LOCK:
        running = bool(_scheduler is not None and _scheduler.running)
        next_run_at = None
        if running and _scheduler is not None:
            job = _scheduler.get_job(SYNC_JOB_ID)
            if job and job.next_run_time:
                next_run_at = job.next_run_time.isoformat()
        return {
            "enabled": SYNC_SCHEDULER_ENABLED,
            "running": running,
            "interval_minutes": _active_interval_minutes,
            "next_run_at": next_run_at,
        }
