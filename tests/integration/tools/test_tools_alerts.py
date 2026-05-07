"""Integration tests for polaris.tools.alerts handlers (feature 37)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from polaris.infra.db.models.alert_history import AlertHistoryModel
from polaris.tools._schemas.alerts import (
    DisableAlertInput,
    EnableAlertInput,
    ListAlertsInput,
    ListRecentTriggersInput,
    UpdateAlertThresholdInput,
)
from polaris.tools.alerts import (
    _disable_alert,
    _enable_alert,
    _list_alerts,
    _list_recent_triggers,
    _update_alert_threshold,
)
from polaris.tools.envelope import ResultCode


@pytest.fixture()
def bootstrapped_db(cli_db):
    """Yield a session with alert_config bootstrapped (12 rows)."""
    engine, _ = cli_db
    # Migration 0005 already populates alert_config; just hand back a session.
    with Session(engine) as session:
        yield session


def test_list_alerts_returns_12_after_bootstrap(bootstrapped_db) -> None:
    result = _list_alerts(ListAlertsInput())
    d = result.to_dict()
    assert d["ok"] is True
    alerts = d["data"]["alerts"]
    assert len(alerts) == 12
    sample = alerts[0]
    assert {"id", "description", "category", "enabled", "thresholds", "default_thresholds"} <= set(
        sample.keys()
    )


def test_list_alerts_returns_empty_when_alert_config_empty(bootstrapped_db) -> None:
    bootstrapped_db.execute(text("DELETE FROM alert_config"))
    bootstrapped_db.commit()

    result = _list_alerts(ListAlertsInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["alerts"] == []


def test_enable_alert_unknown_id_returns_not_found(bootstrapped_db) -> None:
    result = _enable_alert(EnableAlertInput(alert_id="ghost_alert"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.not_found.value


def test_enable_alert_known_id_returns_ok(bootstrapped_db) -> None:
    result = _enable_alert(EnableAlertInput(alert_id="low_balance"))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["alert_id"] == "low_balance"
    assert d["data"]["enabled"] is True


def test_enable_alert_idempotent(bootstrapped_db) -> None:
    r1 = _enable_alert(EnableAlertInput(alert_id="low_balance"))
    r2 = _enable_alert(EnableAlertInput(alert_id="low_balance"))
    assert r1.to_dict()["ok"] is True
    assert r2.to_dict()["ok"] is True
    assert r2.to_dict()["data"]["enabled"] is True


def test_disable_alert_known_id_returns_ok(bootstrapped_db) -> None:
    result = _disable_alert(DisableAlertInput(alert_id="overdue_unpaid"))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["enabled"] is False


def test_disable_alert_idempotent(bootstrapped_db) -> None:
    _disable_alert(DisableAlertInput(alert_id="overdue_unpaid"))
    r2 = _disable_alert(DisableAlertInput(alert_id="overdue_unpaid"))
    assert r2.to_dict()["ok"] is True
    assert r2.to_dict()["data"]["enabled"] is False


def test_disable_alert_unknown_id_returns_not_found(bootstrapped_db) -> None:
    result = _disable_alert(DisableAlertInput(alert_id="ghost_alert"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.not_found.value


def test_update_threshold_valid_persists(bootstrapped_db) -> None:
    result = _update_alert_threshold(
        UpdateAlertThresholdInput(alert_id="idle_personal_spending", key="weeks", value=5)
    )
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["alert_id"] == "idle_personal_spending"
    assert d["data"]["thresholds"] == {"weeks": 5}


def test_update_threshold_unknown_key_returns_invalid_args(bootstrapped_db) -> None:
    result = _update_alert_threshold(
        UpdateAlertThresholdInput(alert_id="low_balance", key="bogus_key", value=1)
    )
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


def test_update_threshold_bad_value_type_returns_invalid_args(bootstrapped_db) -> None:
    result = _update_alert_threshold(
        UpdateAlertThresholdInput(
            alert_id="idle_personal_spending", key="weeks", value="not-a-number"
        )
    )
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


def test_update_threshold_for_alert_without_schema_returns_invalid_args(bootstrapped_db) -> None:
    result = _update_alert_threshold(
        UpdateAlertThresholdInput(alert_id="bills_due_today", key="anything", value=1)
    )
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


def test_update_threshold_unknown_alert_returns_not_found(bootstrapped_db) -> None:
    result = _update_alert_threshold(
        UpdateAlertThresholdInput(alert_id="ghost", key="weeks", value=1)
    )
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.not_found.value


def test_list_recent_triggers_returns_seeded_rows(bootstrapped_db) -> None:
    base = datetime(2026, 4, 20, 8, 0, tzinfo=UTC)
    for i, alert_id in enumerate(["low_balance", "overdue_unpaid", "low_balance"]):
        bootstrapped_db.add(
            AlertHistoryModel(
                id=str(uuid4()),
                alert_id=alert_id,
                triggered_at=base + timedelta(hours=i),
                dedup_key=f"{alert_id}-{i}",
                payload={"i": i},
            )
        )
    bootstrapped_db.commit()

    result = _list_recent_triggers(ListRecentTriggersInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert len(d["data"]["triggers"]) == 3
    item = d["data"]["triggers"][0]
    assert {"id", "alert_id", "triggered_at", "dedup_key", "payload", "notified_at"} <= set(
        item.keys()
    )


def test_list_recent_triggers_filters_by_alert_id(bootstrapped_db) -> None:
    base = datetime(2026, 4, 20, 8, 0, tzinfo=UTC)
    bootstrapped_db.add(
        AlertHistoryModel(
            id=str(uuid4()),
            alert_id="low_balance",
            triggered_at=base,
            dedup_key="lb-1",
            payload={},
        )
    )
    bootstrapped_db.add(
        AlertHistoryModel(
            id=str(uuid4()),
            alert_id="overdue_unpaid",
            triggered_at=base + timedelta(hours=1),
            dedup_key="ou-1",
            payload={},
        )
    )
    bootstrapped_db.commit()

    result = _list_recent_triggers(ListRecentTriggersInput(alert_id="low_balance"))
    d = result.to_dict()
    assert d["ok"] is True
    assert len(d["data"]["triggers"]) == 1
    assert d["data"]["triggers"][0]["alert_id"] == "low_balance"


def test_list_recent_triggers_returns_empty_when_no_history(bootstrapped_db) -> None:
    result = _list_recent_triggers(ListRecentTriggersInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["triggers"] == []
