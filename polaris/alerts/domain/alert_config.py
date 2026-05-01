from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from polaris.alerts.domain.catalog import ALERT_CATALOG
from polaris.alerts.domain.exceptions import UnknownAlertError

_VALID_IDS: frozenset[str] = frozenset(e.alert_id for e in ALERT_CATALOG)


@dataclass
class AlertConfig:
    alert_id: str
    enabled: bool
    thresholds: dict | None
    updated_at: datetime

    def __post_init__(self) -> None:
        if self.alert_id not in _VALID_IDS:
            raise UnknownAlertError(self.alert_id)

    def update_threshold(
        self,
        key: str,
        value: Any,
        *,
        schema_cls: type[BaseModel],
    ) -> None:
        current = self.thresholds or {}
        candidate = {**current, key: value}
        try:
            validated = schema_cls(**candidate)
        except ValidationError as exc:
            raise ValueError(str(exc)) from exc
        self.thresholds = validated.model_dump(mode="json")
