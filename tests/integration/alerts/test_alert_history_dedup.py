"""Tests for AlertHistoryRepository dedup + persist (feature 52)."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.alerts.repository import AlertHistoryRepository
from polaris.infra.db.models.alert_history import AlertHistoryModel


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _trigger(alert_id="bills_due_today", dedup_key="dk-1", payload=None) -> AlertTrigger:
    return AlertTrigger(alert_id=alert_id, dedup_key=dedup_key, payload=payload or {"k": "v"})


def _insert_history(
    session: Session,
    *,
    alert_id: str,
    dedup_key: str,
    notified_at: datetime | None,
    triggered_at: datetime | None = None,
) -> str:
    if triggered_at is None:
        triggered_at = datetime.now(UTC)
    row = AlertHistoryModel(
        id=str(uuid4()),
        alert_id=alert_id,
        dedup_key=dedup_key,
        triggered_at=triggered_at,
        payload={"existing": True},
        notified_at=notified_at,
    )
    session.add(row)
    session.flush()
    return row.id


_NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def test_filter_new_passes_unseen_trigger(clean_db: Session) -> None:
    repo = AlertHistoryRepository(clean_db)
    triggers = [_trigger()]
    out = repo.filter_new(triggers, now=_NOW)
    assert out == triggers


def test_filter_new_blocks_seen_within_ttl(clean_db: Session) -> None:
    _insert_history(
        clean_db,
        alert_id="bills_due_today",
        dedup_key="dk-1",
        notified_at=_NOW - timedelta(minutes=30),
    )
    repo = AlertHistoryRepository(clean_db)
    out = repo.filter_new([_trigger()], now=_NOW)
    assert out == []


def test_filter_new_passes_after_ttl(clean_db: Session) -> None:
    _insert_history(
        clean_db,
        alert_id="overdue_unpaid",
        dedup_key="dk-1",
        notified_at=_NOW - timedelta(days=8),
    )
    repo = AlertHistoryRepository(clean_db)
    out = repo.filter_new([_trigger("overdue_unpaid", "dk-1")], now=_NOW)
    assert len(out) == 1


def test_filter_new_passes_when_pending(clean_db: Session) -> None:
    _insert_history(clean_db, alert_id="bills_due_today", dedup_key="dk-1", notified_at=None)
    repo = AlertHistoryRepository(clean_db)
    out = repo.filter_new([_trigger()], now=_NOW)
    assert len(out) == 1


def test_filter_new_preserves_order(clean_db: Session) -> None:
    _insert_history(
        clean_db,
        alert_id="bills_due_today",
        dedup_key="b",
        notified_at=_NOW - timedelta(minutes=5),
    )
    triggers = [
        _trigger(dedup_key="a"),
        _trigger(dedup_key="b"),
        _trigger(dedup_key="c"),
    ]
    out = AlertHistoryRepository(clean_db).filter_new(triggers, now=_NOW)
    assert [t.dedup_key for t in out] == ["a", "c"]


def test_filter_new_uses_per_alert_ttl_infinite(clean_db: Session) -> None:
    _insert_history(
        clean_db,
        alert_id="installment_freed_next",
        dedup_key="purchase-1",
        notified_at=_NOW - timedelta(days=400),
    )
    out = AlertHistoryRepository(clean_db).filter_new(
        [_trigger("installment_freed_next", "purchase-1")], now=_NOW
    )
    assert out == []


def test_filter_new_with_explicit_override_window(clean_db: Session) -> None:
    _insert_history(
        clean_db,
        alert_id="installment_freed_next",
        dedup_key="purchase-1",
        notified_at=_NOW - timedelta(seconds=2),
    )
    out = AlertHistoryRepository(clean_db).filter_new(
        [_trigger("installment_freed_next", "purchase-1")],
        now=_NOW,
        dedup_window=timedelta(seconds=1),
    )
    assert len(out) == 1


def test_filter_new_unknown_alert_id_uses_default(clean_db: Session, log_sink: io.StringIO) -> None:
    _insert_history(
        clean_db,
        alert_id="totally_made_up",
        dedup_key="x",
        notified_at=_NOW - timedelta(hours=2),
    )
    out = AlertHistoryRepository(clean_db).filter_new([_trigger("totally_made_up", "x")], now=_NOW)
    assert out == []
    assert "unknown alert_id" in log_sink.getvalue()


def test_persist_pending_creates_row_null_notified_at(clean_db: Session) -> None:
    AlertHistoryRepository(clean_db).persist_pending([_trigger()], triggered_at=_NOW)
    clean_db.flush()
    row = clean_db.scalar(select(AlertHistoryModel))
    assert row is not None
    assert row.notified_at is None
    assert row.payload == {"k": "v"}


def test_persist_with_notified_at_sets_timestamp(clean_db: Session) -> None:
    AlertHistoryRepository(clean_db).persist_with_notified_at(
        [_trigger()], triggered_at=_NOW, notified_at=_NOW
    )
    clean_db.flush()
    row = clean_db.scalar(select(AlertHistoryModel))
    assert row is not None
    assert row.notified_at is not None


def test_persist_idempotent_pending_then_notified(clean_db: Session) -> None:
    repo = AlertHistoryRepository(clean_db)
    repo.persist_pending([_trigger()], triggered_at=_NOW)
    repo.persist_with_notified_at(
        [_trigger(payload={"updated": True})], triggered_at=_NOW, notified_at=_NOW
    )
    clean_db.flush()
    rows = clean_db.scalars(select(AlertHistoryModel)).all()
    assert len(rows) == 1
    assert rows[0].notified_at is not None


def test_persist_idempotent_notified_then_pending_preserves_notified_at(
    clean_db: Session,
) -> None:
    repo = AlertHistoryRepository(clean_db)
    repo.persist_with_notified_at([_trigger()], triggered_at=_NOW, notified_at=_NOW)
    clean_db.flush()
    repo.persist_pending(
        [_trigger(payload={"second": True})],
        triggered_at=_NOW + timedelta(seconds=1),
    )
    clean_db.flush()
    row = clean_db.scalar(select(AlertHistoryModel))
    assert row.notified_at is not None
    assert row.payload == {"second": True}


def test_mark_notified_updates_existing_row(clean_db: Session) -> None:
    _insert_history(clean_db, alert_id="bills_due_today", dedup_key="dk-1", notified_at=None)
    AlertHistoryRepository(clean_db).mark_notified([_trigger()], notified_at=_NOW)
    clean_db.flush()
    row = clean_db.scalar(select(AlertHistoryModel))
    assert row.notified_at is not None


def test_mark_notified_warns_for_missing_row(clean_db: Session, log_sink: io.StringIO) -> None:
    AlertHistoryRepository(clean_db).mark_notified([_trigger(dedup_key="ghost")], notified_at=_NOW)
    assert "WARNING" in log_sink.getvalue()
    assert "missing" in log_sink.getvalue()


def test_filter_new_empty_list_returns_empty(clean_db: Session) -> None:
    out = AlertHistoryRepository(clean_db).filter_new([], now=_NOW)
    assert out == []
