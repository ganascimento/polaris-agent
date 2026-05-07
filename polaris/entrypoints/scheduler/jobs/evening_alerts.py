from __future__ import annotations

from polaris.entrypoints.scheduler import scheduled
from polaris.entrypoints.scheduler.jobs.morning_alerts import _run


@scheduled(cron="0 20 * * *")
def run_evening_alerts() -> None:
    _run("evening")
