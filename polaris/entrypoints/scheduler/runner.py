from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from loguru import logger

from polaris.entrypoints.scheduler.registry import _REGISTERED_JOBS
from polaris.infra.config import get_settings

_SCHEDULER: BackgroundScheduler | None = None


class SchedulerAlreadyRunningError(RuntimeError):
    pass


def start() -> None:
    global _SCHEDULER
    if _SCHEDULER is not None and _SCHEDULER.running:
        raise SchedulerAlreadyRunningError("scheduler already started")

    # Side-effect import populates _REGISTERED_JOBS for jobs that haven't
    # been touched yet in this process.
    import polaris.entrypoints.scheduler.jobs  # noqa: F401

    tz = ZoneInfo(get_settings().timezone)
    _SCHEDULER = BackgroundScheduler(timezone=tz)

    registered = 0
    for cron_expr, func in _REGISTERED_JOBS:
        job_id = f"{func.__module__}.{func.__name__}"
        try:
            trigger = CronTrigger.from_crontab(cron_expr, timezone=tz)
            _SCHEDULER.add_job(
                func,
                trigger,
                id=job_id,
                replace_existing=True,
                coalesce=True,
                max_instances=1,
            )
            registered += 1
        except Exception:
            logger.exception("scheduler failed to register job={} cron={}", job_id, cron_expr)

    _SCHEDULER.start()
    logger.info("scheduler started with {} jobs tz={}", registered, tz.key)


def shutdown() -> None:
    global _SCHEDULER
    if _SCHEDULER is None:
        return
    try:
        _SCHEDULER.shutdown(wait=True)
    finally:
        _SCHEDULER = None
    logger.info("scheduler shutdown")


def add_immediate_job_for_tests(func: Callable[..., Any], *, delay_seconds: float = 0.5) -> str:
    if _SCHEDULER is None:
        raise RuntimeError("scheduler not started")
    job_id = f"test.{func.__name__}.{id(func)}"
    run_at = datetime.now(_SCHEDULER.timezone) + timedelta(seconds=delay_seconds)
    _SCHEDULER.add_job(func, DateTrigger(run_date=run_at), id=job_id)
    return job_id


def _reset_for_tests() -> None:
    global _SCHEDULER
    if _SCHEDULER is not None and _SCHEDULER.running:
        try:
            _SCHEDULER.shutdown(wait=False)
        except Exception:
            pass
    _SCHEDULER = None
