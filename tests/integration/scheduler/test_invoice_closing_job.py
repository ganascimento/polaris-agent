"""Tests for invoice_closing cron job (feature 50)."""

from __future__ import annotations

import importlib
import io
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session

from polaris.entrypoints.scheduler import registry, runner
from polaris.infra.config import get_settings
from polaris.infra.db.enums import InvoiceStatus
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from tests.integration.alerts.conftest import make_card, make_invoice, wipe_all


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()
    registry._reset_for_tests()
    runner._reset_for_tests()
    yield
    runner._reset_for_tests()
    registry._reset_for_tests()
    get_settings.cache_clear()


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


@pytest.fixture()
def db(integration_db_session: Session, monkeypatch) -> Session:
    wipe_all(integration_db_session)
    from polaris.infra.db import engine as _engine_module

    @contextmanager
    def fake_get_session():
        yield integration_db_session

    monkeypatch.setattr(_engine_module, "get_session", fake_get_session)
    yield integration_db_session
    integration_db_session.rollback()
    integration_db_session.execute(text("DELETE FROM credit_card_invoice"))
    integration_db_session.execute(text("DELETE FROM credit_card"))
    integration_db_session.execute(text("DELETE FROM ingestion_log"))
    integration_db_session.commit()


def _force_reload() -> None:
    from polaris.entrypoints.scheduler import jobs as jobs_pkg

    importlib.reload(jobs_pkg.invoice_closing)


def test_job_registered() -> None:
    _force_reload()
    matches = [
        cron
        for cron, fn in registry._REGISTERED_JOBS
        if fn.__module__.endswith("invoice_closing") and fn.__name__ == "run_invoice_closing"
    ]
    assert matches == ["0 2 * * *"]


def test_run_closes_due_invoices(db: Session) -> None:
    today = date(2026, 5, 5)
    cid = make_card(db, nickname="Card1")
    iid_due = make_invoice(
        db,
        card_id=cid,
        reference_month="2026-05",
        closing_date=today,
        due_date=date(2026, 5, 12),
        total_value=Decimal("1000.00"),
        status=InvoiceStatus.draft,
    )
    iid_future = make_invoice(
        db,
        card_id=cid,
        reference_month="2026-06",
        closing_date=date(2026, 6, 5),
        due_date=date(2026, 6, 12),
        total_value=Decimal("500.00"),
        status=InvoiceStatus.draft,
    )
    db.commit()

    _force_reload()
    from polaris.entrypoints.scheduler.jobs.invoice_closing import run_invoice_closing

    run_invoice_closing(today=today)

    db.expire_all()
    inv_due = db.get(CreditCardInvoiceModel, iid_due)
    inv_future = db.get(CreditCardInvoiceModel, iid_future)
    assert inv_due.status == InvoiceStatus.closed
    assert inv_future.status == InvoiceStatus.draft


def test_run_idempotent_logs_no_due(db: Session, log_sink: io.StringIO) -> None:
    today = date(2026, 5, 5)
    cid = make_card(db, nickname="Card1")
    make_invoice(
        db,
        card_id=cid,
        reference_month="2026-05",
        closing_date=today,
        due_date=date(2026, 5, 12),
        total_value=Decimal("1000.00"),
        status=InvoiceStatus.draft,
    )
    db.commit()

    _force_reload()
    from polaris.entrypoints.scheduler.jobs.invoice_closing import run_invoice_closing

    run_invoice_closing(today=today)
    run_invoice_closing(today=today)

    output = log_sink.getvalue()
    assert "no due invoices" in output


def test_run_callable_directly(db: Session) -> None:
    _force_reload()
    from polaris.entrypoints.scheduler.jobs.invoice_closing import run_invoice_closing

    run_invoice_closing(today=date(2026, 5, 5))


def test_run_handles_failure_with_rollback(db: Session, log_sink: io.StringIO, monkeypatch) -> None:
    today = date(2026, 5, 5)
    cid = make_card(db, nickname="Card1")
    iid = make_invoice(
        db,
        card_id=cid,
        reference_month="2026-05",
        closing_date=today,
        due_date=date(2026, 5, 12),
        total_value=Decimal("1000.00"),
        status=InvoiceStatus.draft,
    )
    db.commit()

    def boom(self, _today_arg):
        raise RuntimeError("explode")

    from polaris.cards.service import CardsService

    monkeypatch.setattr(CardsService, "close_due_invoices", boom)

    _force_reload()
    from polaris.entrypoints.scheduler.jobs.invoice_closing import run_invoice_closing

    with pytest.raises(RuntimeError):
        run_invoice_closing(today=today)

    db.expire_all()
    inv = db.get(CreditCardInvoiceModel, iid)
    assert inv.status == InvoiceStatus.draft
    assert "ERROR" in log_sink.getvalue()
