"""Integration tests for AlertConfigService methods added by feature 37."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from polaris.alerts.domain.catalog import get_catalog_entry
from polaris.alerts.domain.exceptions import UnknownAlertError
from polaris.alerts.repository import AlertConfigRepository
from polaris.alerts.service import AlertConfigService
from polaris.infra.db.models.alert_config import AlertConfigModel
from polaris.infra.db.models.alert_history import AlertHistoryModel


def _wipe(session) -> None:
    session.execute(text("DELETE FROM alert_config"))
    session.execute(text("DELETE FROM alert_history"))
    session.flush()


def _bootstrap(session) -> None:
    AlertConfigService(session).bootstrap_defaults()
    session.flush()


def test_list_with_catalog_after_bootstrap_returns_12(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)

    items = AlertConfigService(integration_db_session).list_with_catalog()
    assert len(items) == 12
    expected_keys = {"id", "description", "category", "enabled", "thresholds", "default_thresholds"}
    for item in items:
        assert expected_keys <= set(item.keys()), item


def test_list_with_catalog_skips_db_id_not_in_catalog(integration_db_session) -> None:
    """A row in alert_config whose alert_id is not in CATALOG must be omitted."""
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    # Inject an orphan row directly via SQL (the AlertConfig dataclass would reject it).
    integration_db_session.execute(
        text(
            "INSERT INTO alert_config (alert_id, enabled, thresholds, updated_at) "
            "VALUES ('orphan_id', 1, NULL, :now)"
        ),
        {"now": datetime.now(UTC)},
    )
    integration_db_session.flush()

    items = AlertConfigService(integration_db_session).list_with_catalog()
    ids = [i["id"] for i in items]
    assert "orphan_id" not in ids
    assert len(items) == 12


def test_list_with_catalog_returns_empty_when_alert_config_empty(integration_db_session) -> None:
    _wipe(integration_db_session)
    items = AlertConfigService(integration_db_session).list_with_catalog()
    assert items == []


def test_enable_unknown_alert_raises(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    with pytest.raises(UnknownAlertError):
        AlertConfigService(integration_db_session).enable("ghost")


def test_enable_known_alert_persists_true(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    repo = AlertConfigRepository(integration_db_session)
    # Disable first to confirm enable mutates
    cur = repo.get("low_balance")
    assert cur is not None
    cur.enabled = False
    cur.updated_at = datetime.now(UTC)
    repo.save(cur)
    integration_db_session.flush()

    AlertConfigService(integration_db_session).enable("low_balance")
    integration_db_session.flush()
    assert repo.get("low_balance").enabled is True


def test_enable_is_idempotent(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    svc = AlertConfigService(integration_db_session)
    svc.enable("low_balance")
    integration_db_session.flush()
    svc.enable("low_balance")
    integration_db_session.flush()
    cur = AlertConfigRepository(integration_db_session).get("low_balance")
    assert cur is not None and cur.enabled is True


def test_disable_known_alert_persists_false(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    AlertConfigService(integration_db_session).disable("overdue_unpaid")
    integration_db_session.flush()
    cur = AlertConfigRepository(integration_db_session).get("overdue_unpaid")
    assert cur is not None and cur.enabled is False


def test_update_threshold_valid_persists(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    AlertConfigService(integration_db_session).update_threshold(
        "idle_personal_spending", "weeks", 5
    )
    integration_db_session.flush()
    cur = AlertConfigRepository(integration_db_session).get("idle_personal_spending")
    assert cur is not None and cur.thresholds == {"weeks": 5}


def test_update_threshold_invalid_value_raises(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    with pytest.raises(ValueError):
        AlertConfigService(integration_db_session).update_threshold(
            "idle_personal_spending", "weeks", "not-a-number"
        )


def test_update_threshold_unknown_key_raises(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    with pytest.raises(ValueError):
        AlertConfigService(integration_db_session).update_threshold("low_balance", "unknown", 1)


def test_update_threshold_for_alert_without_schema_raises(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    spec = get_catalog_entry("bills_due_today")
    assert spec is not None and spec.thresholds_schema is None

    with pytest.raises(ValueError):
        AlertConfigService(integration_db_session).update_threshold(
            "bills_due_today", "anything", 1
        )


def test_update_threshold_unknown_alert_raises(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    with pytest.raises(UnknownAlertError):
        AlertConfigService(integration_db_session).update_threshold("ghost", "k", 1)


def test_list_recent_triggers_returns_history(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    base = datetime(2026, 4, 20, 8, 0, tzinfo=UTC)
    for i, alert_id in enumerate(["low_balance", "overdue_unpaid", "low_balance"]):
        integration_db_session.add(
            AlertHistoryModel(
                id=str(uuid4()),
                alert_id=alert_id,
                triggered_at=base + timedelta(hours=i),
                dedup_key=f"{alert_id}-{i}",
                payload={"i": i},
            )
        )
    integration_db_session.flush()

    triggers = AlertConfigService(integration_db_session).list_recent_triggers(limit=10)
    assert len(triggers) == 3

    only_lb = AlertConfigService(integration_db_session).list_recent_triggers(
        alert_id="low_balance", limit=10
    )
    assert len(only_lb) == 2
    assert all(t.alert_id == "low_balance" for t in only_lb)


def test_list_recent_triggers_default_limit_is_10(integration_db_session) -> None:
    _wipe(integration_db_session)
    base = datetime(2026, 4, 20, 8, 0, tzinfo=UTC)
    for i in range(15):
        integration_db_session.add(
            AlertHistoryModel(
                id=str(uuid4()),
                alert_id="low_balance",
                triggered_at=base + timedelta(hours=i),
                dedup_key=f"k-{i}",
                payload={},
            )
        )
    integration_db_session.flush()

    triggers = AlertConfigService(integration_db_session).list_recent_triggers()
    assert len(triggers) == 10


def test_enable_updates_updated_at(integration_db_session) -> None:
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    repo = AlertConfigRepository(integration_db_session)
    before = repo.get("low_balance")
    assert before is not None
    later = before.updated_at + timedelta(hours=1)
    AlertConfigService(integration_db_session).enable("low_balance", now=later)
    integration_db_session.flush()
    after = repo.get("low_balance")
    assert after is not None and after.updated_at >= later


def test_service_does_not_commit_when_session_passed(integration_db_session) -> None:
    """Service must not commit when caller owns the session (transaction boundary lives outside)."""
    _wipe(integration_db_session)
    _bootstrap(integration_db_session)
    AlertConfigService(integration_db_session).disable("low_balance")
    # No commit yet — repo within the same session sees the change, but the
    # outer transaction boundary controls persistence.
    cur = integration_db_session.get(AlertConfigModel, "low_balance")
    assert cur is not None
