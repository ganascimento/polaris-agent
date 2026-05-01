from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import ClassVar

from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.services.triggers import AlertTrigger


class AlertRule(ABC):
    alert_id: ClassVar[str]

    @abstractmethod
    def evaluate(
        self, session: Session, *, config: AlertConfig, today: date
    ) -> list[AlertTrigger]: ...


_RULES: dict[str, AlertRule] = {}


def register(rule: AlertRule) -> AlertRule:
    _RULES[rule.alert_id] = rule
    return rule
