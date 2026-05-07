from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from loguru import logger

from polaris.alerts.domain.services.dispatcher import AlertDispatcher
from polaris.entrypoints.scheduler import scheduled
from polaris.infra.db import engine as _engine_module


@scheduled(cron="0 8 * * *")
def run_morning_alerts() -> None:
    _run("morning")


def _run(header: Literal["morning", "evening", "generic"]) -> None:
    now = datetime.now(UTC)
    with _engine_module.get_session() as session:
        try:
            result = AlertDispatcher(session).run(now=now, header=header)
            session.commit()
            logger.info(
                "alerts.{} fired triggers={} sent={}",
                header,
                len(result.triggers),
                result.sent,
            )
        except Exception:
            session.rollback()
            logger.exception("alerts.{} failed", header)
