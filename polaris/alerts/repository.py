from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.exceptions import UnknownAlertError
from polaris.alerts.mapper import (
    AlertConfigMapper,
    AlertHistoryDTO,
    AlertHistoryMapper,
)
from polaris.db.models.alert_config import AlertConfigModel
from polaris.db.models.alert_history import AlertHistoryModel
from polaris.db.upsert import upsert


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
