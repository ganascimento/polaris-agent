from datetime import UTC, date, datetime
from typing import Any

from loguru import logger
from sqlalchemy.orm import Session

import polaris.alerts.domain.services.catalog_rules  # noqa: F401  (populates _RULES)
from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.catalog import ALERT_CATALOG, get_catalog_entry
from polaris.alerts.domain.exceptions import UnknownAlertError
from polaris.alerts.domain.services.rules import _RULES
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.alerts.mapper import AlertHistoryDTO
from polaris.alerts.repository import AlertConfigRepository, AlertHistoryRepository
from polaris.infra.db import engine as _engine_module


class AlertConfigService:
    def __init__(self, session: Session | None = None) -> None:
        self._session = session

    def bootstrap_defaults(self) -> int:
        now = datetime.now(UTC)
        entries = [
            AlertConfig(
                alert_id=e.alert_id,
                enabled=e.default_enabled,
                thresholds=e.default_thresholds,
                updated_at=now,
            )
            for e in ALERT_CATALOG
        ]
        if self._session is not None:
            AlertConfigRepository(self._session).bootstrap(entries)
            return len(entries)
        with _engine_module.get_session() as session:
            try:
                AlertConfigRepository(session).bootstrap(entries)
                session.commit()
            except Exception:
                session.rollback()
                raise
        return len(entries)

    def list_all(self) -> list[AlertConfig]:
        if self._session is not None:
            return AlertConfigRepository(self._session).list_all()
        with _engine_module.get_session() as session:
            return AlertConfigRepository(session).list_all()

    def list_with_catalog(self) -> list[dict[str, Any]]:
        if self._session is not None:
            return self._list_with_catalog(self._session)
        with _engine_module.get_session() as session:
            return self._list_with_catalog(session)

    @staticmethod
    def _list_with_catalog(session: Session) -> list[dict[str, Any]]:
        configs = AlertConfigRepository(session).list_all_known()
        result: list[dict[str, Any]] = []
        for cfg in configs:
            spec = get_catalog_entry(cfg.alert_id)
            if spec is None:
                continue
            result.append(
                {
                    "id": cfg.alert_id,
                    "description": spec.description,
                    "category": spec.category,
                    "enabled": cfg.enabled,
                    "thresholds": cfg.thresholds,
                    "default_thresholds": spec.default_thresholds,
                }
            )
        return result

    def enable(self, alert_id: str, *, now: datetime | None = None) -> AlertConfig:
        return self._set_enabled(alert_id, True, now=now)

    def disable(self, alert_id: str, *, now: datetime | None = None) -> AlertConfig:
        return self._set_enabled(alert_id, False, now=now)

    def _set_enabled(self, alert_id: str, enabled: bool, *, now: datetime | None) -> AlertConfig:
        spec = get_catalog_entry(alert_id)
        if spec is None:
            raise UnknownAlertError(alert_id)
        effective_now = now or datetime.now(UTC)
        if self._session is not None:
            return self._apply_enabled(self._session, spec, alert_id, enabled, effective_now)
        with _engine_module.get_session() as session:
            try:
                cfg = self._apply_enabled(session, spec, alert_id, enabled, effective_now)
                session.commit()
            except Exception:
                session.rollback()
                raise
            return cfg

    @staticmethod
    def _apply_enabled(
        session: Session,
        spec,
        alert_id: str,
        enabled: bool,
        now: datetime,
    ) -> AlertConfig:
        repo = AlertConfigRepository(session)
        existing = repo.get(alert_id)
        if existing is None:
            existing = AlertConfig(
                alert_id=alert_id,
                enabled=enabled,
                thresholds=spec.default_thresholds,
                updated_at=now,
            )
        else:
            existing.enabled = enabled
            existing.updated_at = now
        repo.save(existing)
        return existing

    def update_threshold(
        self,
        alert_id: str,
        key: str,
        value: Any,
        *,
        now: datetime | None = None,
    ) -> AlertConfig:
        spec = get_catalog_entry(alert_id)
        if spec is None:
            raise UnknownAlertError(alert_id)
        if spec.thresholds_schema is None:
            raise ValueError(f"alert {alert_id!r} has no thresholds")
        effective_now = now or datetime.now(UTC)
        if self._session is not None:
            return self._apply_threshold(self._session, spec, alert_id, key, value, effective_now)
        with _engine_module.get_session() as session:
            try:
                cfg = self._apply_threshold(session, spec, alert_id, key, value, effective_now)
                session.commit()
            except Exception:
                session.rollback()
                raise
            return cfg

    @staticmethod
    def _apply_threshold(
        session: Session,
        spec,
        alert_id: str,
        key: str,
        value: Any,
        now: datetime,
    ) -> AlertConfig:
        repo = AlertConfigRepository(session)
        existing = repo.get(alert_id)
        if existing is None:
            existing = AlertConfig(
                alert_id=alert_id,
                enabled=True,
                thresholds=spec.default_thresholds,
                updated_at=now,
            )
        existing.update_threshold(key, value, schema_cls=spec.thresholds_schema)
        existing.updated_at = now
        repo.save(existing)
        return existing

    def list_recent_triggers(
        self,
        *,
        alert_id: str | None = None,
        limit: int = 10,
    ) -> list[AlertHistoryDTO]:
        if self._session is not None:
            return AlertHistoryRepository(self._session).list_recent(alert_id=alert_id, limit=limit)
        with _engine_module.get_session() as session:
            return AlertHistoryRepository(session).list_recent(alert_id=alert_id, limit=limit)


class AlertCatalogService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def evaluate(self, today: date) -> list[AlertTrigger]:
        configs = {c.alert_id: c for c in AlertConfigRepository(self._session).list_all_known()}
        triggers: list[AlertTrigger] = []
        for entry in ALERT_CATALOG:
            cfg = configs.get(entry.alert_id)
            if cfg is None or not cfg.enabled:
                continue
            rule = _RULES.get(entry.alert_id)
            if rule is None:
                logger.warning("alert_rule missing for alert_id={}", entry.alert_id)
                continue
            try:
                triggers.extend(rule.evaluate(self._session, config=cfg, today=today))
            except Exception:
                logger.exception("alert_rule failed alert_id={}", entry.alert_id)
        return triggers
