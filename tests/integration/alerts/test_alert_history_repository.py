"""Integration tests for AlertHistoryRepository (read-only — feature 37)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text

from polaris.alerts.repository import AlertHistoryRepository
from polaris.infra.db.models.alert_history import AlertHistoryModel


def _wipe_history(session) -> None:
    session.execute(text("DELETE FROM alert_history"))
    session.flush()


def _make_history(
    session,
    *,
    alert_id: str,
    triggered_at: datetime,
    dedup_key: str,
    notified_at: datetime | None = None,
    payload: dict | None = None,
) -> str:
    row_id = str(uuid4())
    session.add(
        AlertHistoryModel(
            id=row_id,
            alert_id=alert_id,
            triggered_at=triggered_at,
            dedup_key=dedup_key,
            payload=payload or {},
            notified_at=notified_at,
        )
    )
    session.flush()
    return row_id


def test_history_repo_list_recent_orders_desc(integration_db_session) -> None:
    _wipe_history(integration_db_session)
    base = datetime(2026, 4, 20, 10, 0, tzinfo=UTC)
    _make_history(
        integration_db_session,
        alert_id="low_balance",
        triggered_at=base,
        dedup_key="2026-04-20:lb",
    )
    _make_history(
        integration_db_session,
        alert_id="overdue_unpaid",
        triggered_at=base + timedelta(hours=1),
        dedup_key="2026-04-20:ou",
    )
    _make_history(
        integration_db_session,
        alert_id="invoice_closed",
        triggered_at=base + timedelta(hours=2),
        dedup_key="2026-04-20:ic",
    )

    rows = AlertHistoryRepository(integration_db_session).list_recent(limit=10)
    assert [r.alert_id for r in rows] == ["invoice_closed", "overdue_unpaid", "low_balance"]


def test_history_repo_list_recent_respects_limit(integration_db_session) -> None:
    _wipe_history(integration_db_session)
    base = datetime(2026, 4, 20, 10, 0, tzinfo=UTC)
    for i in range(5):
        _make_history(
            integration_db_session,
            alert_id="low_balance",
            triggered_at=base + timedelta(hours=i),
            dedup_key=f"k-{i}",
        )

    rows = AlertHistoryRepository(integration_db_session).list_recent(limit=3)
    assert len(rows) == 3


def test_history_repo_list_recent_filters_by_alert_id(integration_db_session) -> None:
    _wipe_history(integration_db_session)
    base = datetime(2026, 4, 20, 10, 0, tzinfo=UTC)
    _make_history(
        integration_db_session,
        alert_id="low_balance",
        triggered_at=base,
        dedup_key="lb-1",
    )
    _make_history(
        integration_db_session,
        alert_id="overdue_unpaid",
        triggered_at=base + timedelta(hours=1),
        dedup_key="ou-1",
    )

    rows = AlertHistoryRepository(integration_db_session).list_recent(
        alert_id="low_balance", limit=10
    )
    assert len(rows) == 1
    assert rows[0].alert_id == "low_balance"


def test_history_repo_list_recent_returns_empty_when_no_rows(integration_db_session) -> None:
    _wipe_history(integration_db_session)
    rows = AlertHistoryRepository(integration_db_session).list_recent(limit=10)
    assert rows == []


def test_history_repo_dto_carries_all_fields(integration_db_session) -> None:
    _wipe_history(integration_db_session)
    triggered = datetime(2026, 4, 20, 10, 0, tzinfo=UTC)
    notified = datetime(2026, 4, 20, 10, 0, 5, tzinfo=UTC)
    rid = _make_history(
        integration_db_session,
        alert_id="low_balance",
        triggered_at=triggered,
        dedup_key="dk-1",
        notified_at=notified,
        payload={"foo": "bar"},
    )

    rows = AlertHistoryRepository(integration_db_session).list_recent(limit=10)
    assert len(rows) == 1
    dto = rows[0]
    assert dto.id == rid
    assert dto.alert_id == "low_balance"
    assert dto.dedup_key == "dk-1"
    assert dto.payload == {"foo": "bar"}
    assert dto.notified_at is not None
