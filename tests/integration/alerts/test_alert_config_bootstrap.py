"""Integration tests for AlertConfigService.bootstrap_defaults() and the
AlertConfigRepository.

The session-scoped `integration_db` runs `alembic upgrade head`, which (after
feature 46 lands) will populate `alert_config` via migration 0005. To assert
the **service-level** bootstrap behavior independently, each test wipes
`alert_config` first and then exercises the service or repository against an
empty table.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.catalog import ALERT_CATALOG
from polaris.alerts.repository import AlertConfigRepository
from polaris.alerts.service import AlertConfigService


def _wipe_alert_config(session) -> None:
    session.execute(text("DELETE FROM alert_config"))
    session.flush()


def test_bootstrap_defaults_inserts_12_rows(integration_db_session):
    _wipe_alert_config(integration_db_session)

    inserted = AlertConfigService(integration_db_session).bootstrap_defaults()
    integration_db_session.flush()

    repo = AlertConfigRepository(integration_db_session)
    rows = repo.list_all()

    assert inserted == 12
    assert len(rows) == 12

    by_id = {r.alert_id: r for r in rows}
    for entry in ALERT_CATALOG:
        cfg = by_id[entry.alert_id]
        assert cfg.enabled is entry.default_enabled
        assert cfg.thresholds == entry.default_thresholds


def test_bootstrap_defaults_idempotent(integration_db_session):
    _wipe_alert_config(integration_db_session)

    AlertConfigService(integration_db_session).bootstrap_defaults()
    integration_db_session.flush()
    first = AlertConfigRepository(integration_db_session).list_all()
    first_snapshot = [(c.alert_id, c.enabled, c.thresholds, c.updated_at) for c in first]

    AlertConfigService(integration_db_session).bootstrap_defaults()
    integration_db_session.flush()
    second = AlertConfigRepository(integration_db_session).list_all()
    second_snapshot = [(c.alert_id, c.enabled, c.thresholds, c.updated_at) for c in second]

    assert second_snapshot == first_snapshot
    assert len(second) == 12


def test_bootstrap_defaults_does_not_overwrite_user_changes(integration_db_session):
    _wipe_alert_config(integration_db_session)

    repo = AlertConfigRepository(integration_db_session)
    AlertConfigService(integration_db_session).bootstrap_defaults()
    integration_db_session.flush()

    user_change = AlertConfig(
        alert_id="low_balance",
        enabled=False,
        thresholds={"min_balance": -250},
        updated_at=datetime.now(UTC),
    )
    repo.save(user_change)
    integration_db_session.flush()

    AlertConfigService(integration_db_session).bootstrap_defaults()
    integration_db_session.flush()

    after = repo.get("low_balance")
    assert after is not None
    assert after.enabled is False
    assert after.thresholds == {"min_balance": -250}


def test_repository_save_updates_user_changes(integration_db_session):
    _wipe_alert_config(integration_db_session)

    repo = AlertConfigRepository(integration_db_session)
    repo.save(
        AlertConfig(
            alert_id="overdue_unpaid",
            enabled=True,
            thresholds=None,
            updated_at=datetime.now(UTC),
        )
    )
    integration_db_session.flush()

    repo.save(
        AlertConfig(
            alert_id="overdue_unpaid",
            enabled=False,
            thresholds=None,
            updated_at=datetime.now(UTC),
        )
    )
    integration_db_session.flush()
    assert repo.get("overdue_unpaid").enabled is False

    repo.save(
        AlertConfig(
            alert_id="overdue_unpaid",
            enabled=True,
            thresholds=None,
            updated_at=datetime.now(UTC),
        )
    )
    integration_db_session.flush()
    assert repo.get("overdue_unpaid").enabled is True


def test_repository_get_returns_none_for_missing_id(integration_db_session):
    _wipe_alert_config(integration_db_session)
    repo = AlertConfigRepository(integration_db_session)
    assert repo.get("low_balance") is None


def test_repository_list_all_returns_ordered_by_alert_id(integration_db_session):
    _wipe_alert_config(integration_db_session)

    AlertConfigService(integration_db_session).bootstrap_defaults()
    integration_db_session.flush()

    rows = AlertConfigRepository(integration_db_session).list_all()
    ids = [r.alert_id for r in rows]
    assert ids == sorted(ids)


def test_repository_list_all_empty_when_table_empty(integration_db_session):
    _wipe_alert_config(integration_db_session)
    rows = AlertConfigRepository(integration_db_session).list_all()
    assert rows == []


def test_service_owns_session_when_not_passed(cli_db):
    engine, fake_get_session = cli_db

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM alert_config"))

    inserted = AlertConfigService(session=None).bootstrap_defaults()
    assert inserted == 12

    with fake_get_session() as session:
        rows = AlertConfigRepository(session).list_all()
    assert len(rows) == 12
    assert {r.alert_id for r in rows} == {e.alert_id for e in ALERT_CATALOG}
