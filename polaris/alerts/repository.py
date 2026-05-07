from datetime import UTC, datetime, timedelta
from uuid import uuid4

from loguru import logger
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.exceptions import UnknownAlertError
from polaris.alerts.domain.services.dedup_policy import (
    DEDUP_TTL,
    DEFAULT_DEDUP_TTL,
)
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.alerts.mapper import (
    AlertConfigMapper,
    AlertHistoryDTO,
    AlertHistoryMapper,
)
from polaris.infra.db.models.alert_config import AlertConfigModel
from polaris.infra.db.models.alert_history import AlertHistoryModel
from polaris.infra.db.upsert import upsert


class AlertConfigRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self) -> list[AlertConfig]:
        rows = self._session.scalars(
            select(AlertConfigModel).order_by(AlertConfigModel.alert_id)
        ).all()
        return [AlertConfigMapper.to_entity(r) for r in rows]

    def list_all_known(self) -> list[AlertConfig]:
        """Map every row, skipping (with warning) entries whose alert_id is no
        longer in the in-code catalog."""
        rows = self._session.scalars(
            select(AlertConfigModel).order_by(AlertConfigModel.alert_id)
        ).all()
        result: list[AlertConfig] = []
        for r in rows:
            try:
                result.append(AlertConfigMapper.to_entity(r))
            except UnknownAlertError as exc:
                logger.warning("alert_config has unknown id: {}", exc.alert_id)
        return result

    def get(self, alert_id: str) -> AlertConfig | None:
        row = self._session.get(AlertConfigModel, alert_id)
        return AlertConfigMapper.to_entity(row) if row else None

    def save(self, config: AlertConfig) -> None:
        upsert(
            self._session,
            AlertConfigModel,
            conflict_columns=("alert_id",),
            values=AlertConfigMapper.to_values(config),
        )

    def bootstrap(self, entries: list[AlertConfig]) -> None:
        if not entries:
            return
        upsert(
            self._session,
            AlertConfigModel,
            conflict_columns=("alert_id",),
            values=[AlertConfigMapper.to_values(e) for e in entries],
            update_columns=[],
        )


class AlertHistoryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_recent(
        self,
        *,
        alert_id: str | None = None,
        limit: int,
    ) -> list[AlertHistoryDTO]:
        stmt = (
            select(AlertHistoryModel).order_by(AlertHistoryModel.triggered_at.desc()).limit(limit)
        )
        if alert_id is not None:
            stmt = stmt.where(AlertHistoryModel.alert_id == alert_id)
        rows = self._session.scalars(stmt).all()
        return [AlertHistoryMapper.to_entity(r) for r in rows]

    def filter_new(
        self,
        triggers: list[AlertTrigger],
        *,
        now: datetime | None = None,
        dedup_window: timedelta | None = None,
    ) -> list[AlertTrigger]:
        if not triggers:
            return []
        effective_now = now or datetime.now(UTC)
        keys = list({(t.alert_id, t.dedup_key) for t in triggers})
        rows = self._session.scalars(
            select(AlertHistoryModel).where(
                tuple_(AlertHistoryModel.alert_id, AlertHistoryModel.dedup_key).in_(keys)
            )
        ).all()
        seen = {(r.alert_id, r.dedup_key): r for r in rows}
        kept: list[AlertTrigger] = []
        for trig in triggers:
            row = seen.get((trig.alert_id, trig.dedup_key))
            if row is None or row.notified_at is None:
                kept.append(trig)
                continue
            ttl = dedup_window if dedup_window is not None else _resolve_ttl(trig.alert_id)
            if ttl is None:
                continue
            notified_at = _ensure_utc(row.notified_at)
            if effective_now - notified_at > ttl:
                kept.append(trig)
        logger.debug("alert_history.filter_new triggers={} kept={}", len(triggers), len(kept))
        return kept

    def persist_pending(self, triggers: list[AlertTrigger], *, triggered_at: datetime) -> None:
        if not triggers:
            return
        upsert(
            self._session,
            AlertHistoryModel,
            conflict_columns=("alert_id", "dedup_key"),
            values=[
                {
                    "id": str(uuid4()),
                    "alert_id": t.alert_id,
                    "dedup_key": t.dedup_key,
                    "payload": t.payload,
                    "triggered_at": triggered_at,
                    "notified_at": None,
                }
                for t in triggers
            ],
            update_columns=("payload", "triggered_at"),
        )

    def persist_with_notified_at(
        self,
        triggers: list[AlertTrigger],
        *,
        triggered_at: datetime,
        notified_at: datetime | None,
    ) -> None:
        if not triggers:
            return
        upsert(
            self._session,
            AlertHistoryModel,
            conflict_columns=("alert_id", "dedup_key"),
            values=[
                {
                    "id": str(uuid4()),
                    "alert_id": t.alert_id,
                    "dedup_key": t.dedup_key,
                    "payload": t.payload,
                    "triggered_at": triggered_at,
                    "notified_at": notified_at,
                }
                for t in triggers
            ],
            update_columns=("payload", "triggered_at", "notified_at"),
        )

    def mark_notified(self, triggers: list[AlertTrigger], *, notified_at: datetime) -> None:
        for trig in triggers:
            row = self._session.scalar(
                select(AlertHistoryModel).where(
                    AlertHistoryModel.alert_id == trig.alert_id,
                    AlertHistoryModel.dedup_key == trig.dedup_key,
                )
            )
            if row is None:
                logger.warning(
                    "alert_history.mark_notified missing alert_id={} dedup_key={}",
                    trig.alert_id,
                    trig.dedup_key,
                )
                continue
            row.notified_at = notified_at
        self._session.flush()


def _resolve_ttl(alert_id: str) -> timedelta | None:
    if alert_id not in DEDUP_TTL:
        logger.warning("alert_history: unknown alert_id={} using default TTL", alert_id)
        return DEFAULT_DEDUP_TTL
    return DEDUP_TTL[alert_id]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt
