"""Tests for AlertCatalogService.evaluate dispatcher (feature 47)."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import pytest
from loguru import logger
from sqlalchemy.orm import Session

from polaris.alerts.domain.catalog import ALERT_CATALOG
from polaris.alerts.domain.services.rules import _RULES
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.alerts.repository import AlertConfigRepository
from polaris.alerts.service import AlertCatalogService, AlertConfigService
from polaris.infra.db.enums import TransactionCategory
from tests.integration.alerts.conftest import make_bank_tx, make_entry


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def test_evaluate_returns_only_for_enabled_alerts(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    AlertConfigService(seeded_config).disable("idle_personal_spending")
    AlertConfigService(seeded_config).disable("low_balance")
    seeded_config.flush()

    make_entry(
        seeded_config,
        template_id=None,
        reference_month="2026-05",
        description="Aluguel",
        category="housing",
        due_date=today,
        value=Decimal("1500.00"),
    )

    triggers = AlertCatalogService(seeded_config).evaluate(today)
    fired_ids = {t.alert_id for t in triggers}
    assert "idle_personal_spending" not in fired_ids
    assert "low_balance" not in fired_ids
    assert "bills_due_today" in fired_ids


def test_evaluate_aggregates_in_catalog_order(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    make_entry(
        seeded_config,
        template_id=None,
        reference_month="2026-05",
        description="Aluguel",
        category="housing",
        due_date=today,
        value=Decimal("1500.00"),
    )
    triggers = AlertCatalogService(seeded_config).evaluate(today)
    catalog_order = [e.alert_id for e in ALERT_CATALOG]
    seen = [t.alert_id for t in triggers]
    indices = [catalog_order.index(aid) for aid in seen]
    assert indices == sorted(indices), seen


def test_evaluate_logs_and_continues_on_rule_error(
    seeded_config: Session, log_sink: io.StringIO, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date(2026, 5, 15)
    make_entry(
        seeded_config,
        template_id=None,
        reference_month="2026-05",
        description="Aluguel",
        category="housing",
        due_date=today,
        value=Decimal("1500.00"),
    )

    class BoomRule:
        alert_id = "low_balance"

        def evaluate(self, *args, **kwargs) -> list[AlertTrigger]:
            raise RuntimeError("boom")

    monkeypatch.setitem(_RULES, "low_balance", BoomRule())

    triggers = AlertCatalogService(seeded_config).evaluate(today)
    output = log_sink.getvalue()
    assert "ERROR" in output
    assert "low_balance" in output
    assert any(t.alert_id == "bills_due_today" for t in triggers)


def test_evaluate_reads_thresholds_from_db(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    AlertConfigService(seeded_config).update_threshold(
        "low_balance", "min_balance", Decimal("100000")
    )
    seeded_config.flush()

    make_bank_tx(
        seeded_config,
        occurred_at=date(2026, 5, 1),
        value=Decimal("500.00"),
        description="Salário",
        category=TransactionCategory.income.value,
    )

    triggers = AlertCatalogService(seeded_config).evaluate(today)
    fired_ids = {t.alert_id for t in triggers}
    assert "low_balance" in fired_ids


def test_evaluate_does_not_persist_to_alert_history(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    make_entry(
        seeded_config,
        template_id=None,
        reference_month="2026-05",
        description="Aluguel",
        category="housing",
        due_date=today,
        value=Decimal("1500.00"),
    )
    AlertCatalogService(seeded_config).evaluate(today)

    from sqlalchemy import select

    from polaris.infra.db.models.alert_history import AlertHistoryModel

    rows = seeded_config.scalars(select(AlertHistoryModel)).all()
    assert rows == []


def test_evaluate_deterministic_across_runs(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    for desc in ("Aluguel", "Internet", "Energia"):
        make_entry(
            seeded_config,
            template_id=None,
            reference_month="2026-05",
            description=desc,
            category="housing",
            due_date=today,
            value=Decimal("100.00"),
        )
    a = AlertCatalogService(seeded_config).evaluate(today)
    b = AlertCatalogService(seeded_config).evaluate(today)
    assert [(t.alert_id, t.dedup_key) for t in a] == [(t.alert_id, t.dedup_key) for t in b]


def test_evaluate_skips_unknown_alert_ids_silently(seeded_config: Session) -> None:
    today = date(2026, 5, 15)
    triggers = AlertCatalogService(seeded_config).evaluate(today)
    for t in triggers:
        assert t.alert_id in {e.alert_id for e in ALERT_CATALOG}


def test_evaluate_with_empty_alert_config(clean_db: Session) -> None:
    today = date(2026, 5, 15)
    repo = AlertConfigRepository(clean_db)
    assert repo.list_all() == []
    triggers = AlertCatalogService(clean_db).evaluate(today)
    assert triggers == []
