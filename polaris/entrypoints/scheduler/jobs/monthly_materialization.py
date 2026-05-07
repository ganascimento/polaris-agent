"""Cron job stub for monthly materialisation.

The scheduler infrastructure (APScheduler) lives in feature 45 and the cron
registration `@scheduled(cron="0 1 1 * *")` lives in feature 49. This module
exposes the bare entrypoint that those features will wrap:

    from polaris.entrypoints.scheduler.jobs.monthly_materialization import (
        run_monthly_materialization,
    )
    run_monthly_materialization()  # uses today's year+month

The function owns the transaction (UoW boundary): opens a session, calls the
service, commits or rolls back.
"""

from __future__ import annotations

from datetime import date

from loguru import logger

from polaris.entrypoints.scheduler import scheduled
from polaris.expenses import ExpensesService
from polaris.infra.db import engine as _engine_module


@scheduled(cron="0 1 1 * *")
def run_monthly_materialization(*, today: date | None = None) -> None:
    today = today or date.today()
    reference_month = f"{today.year:04d}-{today.month:02d}"
    with _engine_module.get_session() as session:
        try:
            ExpensesService(session).materialize_month(reference_month)
            session.commit()
        except Exception:
            logger.exception("monthly_materialization: rollback for {}", reference_month)
            session.rollback()
            raise
