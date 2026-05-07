from dataclasses import dataclass
from datetime import datetime
from typing import Any

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.alert_config import AlertConfigModel
from polaris.infra.db.models.alert_history import AlertHistoryModel


class AlertConfigMapper(Mapper[AlertConfigModel, AlertConfig]):
    model = AlertConfigModel
    entity = AlertConfig

    @classmethod
    def to_values(cls, entity: AlertConfig) -> dict[str, Any]:
        return {
            "alert_id": entity.alert_id,
            "enabled": entity.enabled,
            "thresholds": entity.thresholds,
            "updated_at": entity.updated_at,
        }


@dataclass
class AlertHistoryDTO:
    id: str
    alert_id: str
    triggered_at: datetime
    dedup_key: str
    payload: dict
    notified_at: datetime | None


class AlertHistoryMapper(Mapper[AlertHistoryModel, AlertHistoryDTO]):
    model = AlertHistoryModel
    entity = AlertHistoryDTO
