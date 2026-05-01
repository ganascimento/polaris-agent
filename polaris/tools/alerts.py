from collections.abc import Callable

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import BaseModel, ValidationError

from polaris.alerts.domain.catalog import ALERT_CATALOG
from polaris.alerts.domain.exceptions import UnknownAlertError
from polaris.alerts.service import AlertConfigService
from polaris.db import engine as _engine_module
from polaris.tools._schemas.alerts import (
    DisableAlertInput,
    EnableAlertInput,
    ListAlertsInput,
    ListRecentTriggersInput,
    UpdateAlertThresholdInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = (
    "list/enable/disable alerts, adjust alert thresholds, list recent alert triggers"
)


def _valid_ids_hint() -> str:
    return ", ".join(sorted(e.alert_id for e in ALERT_CATALOG))


def _list_alerts(_args: ListAlertsInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            alerts = AlertConfigService(session).list_with_catalog()
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"alerts": alerts})


def _enable_alert(args: EnableAlertInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            cfg = AlertConfigService(session).enable(args.alert_id)
            session.commit()
        except UnknownAlertError:
            session.rollback()
            return Result.from_fail(
                ResultCode.not_found,
                f"alert id {args.alert_id!r} not in catalog",
                retry_hint=f"valid: {_valid_ids_hint()}",
            )
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"alert_id": cfg.alert_id, "enabled": cfg.enabled})


def _disable_alert(args: DisableAlertInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            cfg = AlertConfigService(session).disable(args.alert_id)
            session.commit()
        except UnknownAlertError:
            session.rollback()
            return Result.from_fail(
                ResultCode.not_found,
                f"alert id {args.alert_id!r} not in catalog",
                retry_hint=f"valid: {_valid_ids_hint()}",
            )
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"alert_id": cfg.alert_id, "enabled": cfg.enabled})


def _update_alert_threshold(args: UpdateAlertThresholdInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            cfg = AlertConfigService(session).update_threshold(args.alert_id, args.key, args.value)
            session.commit()
        except UnknownAlertError:
            session.rollback()
            return Result.from_fail(
                ResultCode.not_found,
                f"alert id {args.alert_id!r} not in catalog",
                retry_hint=f"valid: {_valid_ids_hint()}",
            )
        except ValueError as exc:
            session.rollback()
            return Result.from_fail(
                ResultCode.invalid_args,
                str(exc),
                retry_hint="check the threshold key and value type for this alert",
            )
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"alert_id": cfg.alert_id, "thresholds": cfg.thresholds})


def _list_recent_triggers(args: ListRecentTriggersInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            triggers = AlertConfigService(session).list_recent_triggers(
                alert_id=args.alert_id, limit=args.limit
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "triggers": [
                {
                    "id": t.id,
                    "alert_id": t.alert_id,
                    "triggered_at": t.triggered_at.isoformat(),
                    "dedup_key": t.dedup_key,
                    "payload": t.payload,
                    "notified_at": t.notified_at.isoformat() if t.notified_at else None,
                }
                for t in triggers
            ]
        }
    )


def _wrap(handler: Callable, model: type[BaseModel], name: str) -> Callable:
    def _wrapped(**kwargs) -> Result:
        try:
            args = model(**kwargs)
        except ValidationError as exc:
            logger.warning("tool {} input rejected by pydantic: {}", name, exc)
            first = exc.errors()[0] if exc.errors() else {"msg": "validation failed"}
            return Result.from_fail(
                ResultCode.invalid_args,
                f"invalid arguments: {first.get('msg', 'validation failed')}",
                retry_hint="check the schema and retry",
            )
        return handler(args)

    _wrapped.__name__ = name
    return _wrapped


_TOOL_DEFS: list[tuple[str, str, Callable, type[BaseModel]]] = [
    (
        "list_alerts",
        "List the 12 alerts in the catalog with current enabled state and thresholds.",
        _list_alerts,
        ListAlertsInput,
    ),
    (
        "enable_alert",
        "Enable an alert by its catalog id.",
        _enable_alert,
        EnableAlertInput,
    ),
    (
        "disable_alert",
        "Disable an alert by its catalog id (reversible via enable_alert).",
        _disable_alert,
        DisableAlertInput,
    ),
    (
        "update_alert_threshold",
        (
            "Update a single threshold key for an alert. "
            "The value is validated against the alert's threshold schema."
        ),
        _update_alert_threshold,
        UpdateAlertThresholdInput,
    ),
    (
        "list_recent_triggers",
        (
            "List recent alert triggers from the audit history, "
            "newest first, optionally filtered by alert_id."
        ),
        _list_recent_triggers,
        ListRecentTriggersInput,
    ),
]


def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
    _ = context
    return [
        StructuredTool.from_function(
            name=name,
            description=desc,
            func=_wrap(handler, schema, name),
            args_schema=schema,
        )
        for name, desc, handler, schema in _TOOL_DEFS
    ]


register_group(
    ToolGroup(
        name="alerts",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
