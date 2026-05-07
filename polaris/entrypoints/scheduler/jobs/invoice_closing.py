from __future__ import annotations

from datetime import date

from loguru import logger

from polaris.cards.service import CardsService
from polaris.entrypoints.scheduler import scheduled
from polaris.infra.db import engine as _engine_module


@scheduled(cron="0 2 * * *")
def run_invoice_closing(today: date | None = None) -> None:
    effective_today = today or date.today()
    with _engine_module.get_session() as session:
        try:
            closed = CardsService(session).close_due_invoices(effective_today)
            session.commit()
            if closed:
                logger.info(
                    "invoice_closing fired closed_count={} today={}",
                    len(closed),
                    effective_today.isoformat(),
                )
            else:
                logger.info(
                    "invoice_closing: no due invoices today={}",
                    effective_today.isoformat(),
                )
        except Exception:
            session.rollback()
            logger.exception("invoice_closing failed today={}", effective_today.isoformat())
            raise
