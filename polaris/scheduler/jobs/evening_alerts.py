from __future__ import annotations

from polaris.scheduler import scheduled
from polaris.scheduler.jobs.morning_alerts import _run


@scheduled(cron="0 20 * * *")
def run_evening_alerts() -> None:
    _run("evening")
