"""Tests for the 12 deterministic alert rules (feature 47)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.catalog import get_catalog_entry
from polaris.alerts.domain.services.rules import _RULES
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.db.enums import (
    ExpenseKind,
    InvoiceStatus,
    SubscriptionSubcategory,
    TransactionCategory,
)
from tests.integration.alerts.conftest import (
    make_bank_tx,
    make_card,
    make_commitment,
    make_entry,
    make_invoice,
    make_purchase,
    make_template,
)

UTC_NOON = time(12, 0)


def _config(alert_id: str, *, thresholds: dict | None = None) -> AlertConfig:
    spec = get_catalog_entry(alert_id)
    assert spec is not None
    return AlertConfig(
        alert_id=alert_id,
        enabled=True,
        thresholds=thresholds if thresholds is not None else spec.default_thresholds,
        updated_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# bills_due_today
# ---------------------------------------------------------------------------


class TestBillsDueToday:
    def test_does_not_fire_when_no_bills_today(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Aluguel",
            category="housing",
            due_date=today + timedelta(days=2),
            value=Decimal("1000.00"),
        )
        rule = _RULES["bills_due_today"]
        triggers = rule.evaluate(clean_db, config=_config("bills_due_today"), today=today)
        assert triggers == []

    def test_fires_for_each_unpaid_bill_due_today(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        eid1 = make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Aluguel",
            category="housing",
            due_date=today,
            value=Decimal("1500.00"),
        )
        eid2 = make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Internet",
            category="housing",
            due_date=today,
            value=Decimal("100.00"),
        )
        make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Pago",
            category="housing",
            due_date=today,
            value=Decimal("50.00"),
            paid=True,
        )
        rule = _RULES["bills_due_today"]
        triggers = rule.evaluate(clean_db, config=_config("bills_due_today"), today=today)
        assert len(triggers) == 2
        ids = {t.payload["entry_id"] for t in triggers}
        assert ids == {eid1, eid2}
        for t in triggers:
            assert t.alert_id == "bills_due_today"
            assert t.dedup_key == f"{today.isoformat()}:{t.payload['entry_id']}"
            assert t.payload["due_date"] == today.isoformat()
            assert "description" in t.payload
            assert "value" in t.payload


# ---------------------------------------------------------------------------
# overdue_unpaid
# ---------------------------------------------------------------------------


class TestOverdueUnpaid:
    def test_does_not_fire_when_all_paid(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Aluguel",
            category="housing",
            due_date=today - timedelta(days=10),
            value=Decimal("1500.00"),
            paid=True,
        )
        rule = _RULES["overdue_unpaid"]
        triggers = rule.evaluate(clean_db, config=_config("overdue_unpaid"), today=today)
        assert triggers == []

    def test_fires_one_trigger_per_overdue_entry(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        eid_old = make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-04",
            description="Conta velha",
            category="housing",
            due_date=date(2026, 4, 30),
            value=Decimal("200.00"),
        )
        eid_recent = make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Conta recente",
            category="housing",
            due_date=date(2026, 5, 14),
            value=Decimal("100.00"),
        )
        rule = _RULES["overdue_unpaid"]
        triggers = rule.evaluate(clean_db, config=_config("overdue_unpaid"), today=today)
        assert len(triggers) == 2
        ids = {t.dedup_key for t in triggers}
        assert ids == {eid_old, eid_recent}
        for t in triggers:
            assert t.alert_id == "overdue_unpaid"
            assert t.payload["days_overdue"] >= 1


# ---------------------------------------------------------------------------
# low_balance
# ---------------------------------------------------------------------------


class TestLowBalance:
    def test_fires_when_projected_balance_below_min(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_bank_tx(
            clean_db,
            occurred_at=date(2026, 5, 1),
            value=Decimal("500.00"),
            description="Salário",
            category=TransactionCategory.income.value,
        )
        make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Aluguel",
            category="housing",
            due_date=date(2026, 5, 20),
            value=Decimal("1000.00"),
        )
        rule = _RULES["low_balance"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("low_balance", thresholds={"min_balance": 0}),
            today=today,
        )
        assert len(triggers) == 1
        t = triggers[0]
        assert t.alert_id == "low_balance"
        assert t.dedup_key == "2026-05"
        assert t.payload["reference_month"] == "2026-05"
        assert Decimal(t.payload["projected_balance"]) < Decimal(t.payload["min_balance"])

    def test_does_not_fire_when_balance_at_threshold(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_bank_tx(
            clean_db,
            occurred_at=date(2026, 5, 1),
            value=Decimal("1000.00"),
            description="Salário",
            category=TransactionCategory.income.value,
        )
        make_entry(
            clean_db,
            template_id=None,
            reference_month="2026-05",
            description="Aluguel",
            category="housing",
            due_date=date(2026, 5, 20),
            value=Decimal("500.00"),
        )
        rule = _RULES["low_balance"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("low_balance", thresholds={"min_balance": 0}),
            today=today,
        )
        assert triggers == []


# ---------------------------------------------------------------------------
# invoice_above_average
# ---------------------------------------------------------------------------


class TestInvoiceAboveAverage:
    def test_fires_when_current_above_threshold(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        cid = make_card(clean_db, nickname="Nubank")
        for ref, due in [
            ("2026-02", date(2026, 2, 10)),
            ("2026-03", date(2026, 3, 10)),
            ("2026-04", date(2026, 4, 10)),
        ]:
            make_invoice(
                clean_db,
                card_id=cid,
                reference_month=ref,
                closing_date=date(int(ref[:4]), int(ref[5:]), 5),
                due_date=due,
                total_value=Decimal("1000.00"),
                status=InvoiceStatus.closed,
            )
        make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-05",
            closing_date=date(2026, 5, 5),
            due_date=date(2026, 5, 10),
            total_value=Decimal("1500.00"),
            status=InvoiceStatus.draft,
        )
        rule = _RULES["invoice_above_average"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("invoice_above_average", thresholds={"pct_above_avg_3m": 20}),
            today=today,
        )
        assert len(triggers) == 1
        t = triggers[0]
        assert t.alert_id == "invoice_above_average"
        assert t.dedup_key == f"2026-05:{cid}"
        assert t.payload["card_nickname"] == "Nubank"
        assert Decimal(t.payload["current_total"]) == Decimal("1500.00")
        assert Decimal(t.payload["avg_3m"]) == Decimal("1000.00")

    def test_skips_card_with_less_than_3_history(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        cid = make_card(clean_db, nickname="Itau")
        make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-04",
            closing_date=date(2026, 4, 5),
            due_date=date(2026, 4, 10),
            total_value=Decimal("100.00"),
            status=InvoiceStatus.closed,
        )
        make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-05",
            closing_date=date(2026, 5, 5),
            due_date=date(2026, 5, 10),
            total_value=Decimal("99999.00"),
            status=InvoiceStatus.draft,
        )
        rule = _RULES["invoice_above_average"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("invoice_above_average"),
            today=today,
        )
        assert triggers == []

    def test_skips_zero_average_without_dividing_by_zero(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        cid = make_card(clean_db, nickname="Nubank")
        for ref in ("2026-02", "2026-03", "2026-04"):
            make_invoice(
                clean_db,
                card_id=cid,
                reference_month=ref,
                closing_date=date(int(ref[:4]), int(ref[5:]), 5),
                due_date=date(int(ref[:4]), int(ref[5:]), 10),
                total_value=Decimal("0.00"),
                status=InvoiceStatus.closed,
            )
        make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-05",
            closing_date=date(2026, 5, 5),
            due_date=date(2026, 5, 10),
            total_value=Decimal("1500.00"),
            status=InvoiceStatus.draft,
        )
        rule = _RULES["invoice_above_average"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("invoice_above_average", thresholds={"pct_above_avg_3m": 20}),
            today=today,
        )
        assert triggers == []


# ---------------------------------------------------------------------------
# category_over_average
# ---------------------------------------------------------------------------


class TestCategoryOverAverage:
    def test_fires_when_mtd_above_avg_threshold(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        for ref in ("2026-02", "2026-03", "2026-04"):
            y, m = int(ref[:4]), int(ref[5:])
            make_bank_tx(
                clean_db,
                occurred_at=date(y, m, 10),
                value=Decimal("-100.00"),
                description="iFood",
                category=TransactionCategory.food.value,
            )
        make_bank_tx(
            clean_db,
            occurred_at=date(2026, 5, 5),
            value=Decimal("-200.00"),
            description="iFood",
            category=TransactionCategory.food.value,
        )
        rule = _RULES["category_over_average"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("category_over_average", thresholds={"pct_of_avg_3m": 100}),
            today=today,
        )
        food = [t for t in triggers if t.payload["category"] == TransactionCategory.food.value]
        assert len(food) == 1
        t = food[0]
        assert t.dedup_key == f"2026-05:{TransactionCategory.food.value}"
        assert Decimal(t.payload["current"]) == Decimal("200.00")
        assert Decimal(t.payload["avg_3m"]) == Decimal("100.00")

    def test_does_not_fire_when_below_avg(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        for ref in ("2026-02", "2026-03", "2026-04"):
            y, m = int(ref[:4]), int(ref[5:])
            make_bank_tx(
                clean_db,
                occurred_at=date(y, m, 10),
                value=Decimal("-100.00"),
                description="iFood",
                category=TransactionCategory.food.value,
            )
        make_bank_tx(
            clean_db,
            occurred_at=date(2026, 5, 5),
            value=Decimal("-50.00"),
            description="iFood",
            category=TransactionCategory.food.value,
        )
        rule = _RULES["category_over_average"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("category_over_average", thresholds={"pct_of_avg_3m": 100}),
            today=today,
        )
        assert all(t.payload["category"] != TransactionCategory.food.value for t in triggers)


# ---------------------------------------------------------------------------
# idle_personal_spending
# ---------------------------------------------------------------------------


class TestIdlePersonalSpending:
    def test_fires_when_no_leisure_in_window(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_bank_tx(
            clean_db,
            occurred_at=date(2026, 5, 1),
            value=Decimal("-500.00"),
            description="Aluguel",
            category=TransactionCategory.housing.value,
        )
        rule = _RULES["idle_personal_spending"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("idle_personal_spending", thresholds={"weeks": 3}),
            today=today,
        )
        assert len(triggers) == 1
        t = triggers[0]
        assert t.alert_id == "idle_personal_spending"
        assert t.dedup_key == today.isoformat()
        assert t.payload["weeks"] == 3
        assert "since" in t.payload

    def test_does_not_fire_when_recent_leisure_spend(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_bank_tx(
            clean_db,
            occurred_at=date(2026, 5, 5),
            value=Decimal("-50.00"),
            description="Cinema",
            category=TransactionCategory.leisure_and_personal.value,
        )
        rule = _RULES["idle_personal_spending"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("idle_personal_spending", thresholds={"weeks": 3}),
            today=today,
        )
        assert triggers == []


# ---------------------------------------------------------------------------
# new_subscription
# ---------------------------------------------------------------------------


class TestNewSubscription:
    def test_fires_for_template_subscription_in_current_month(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        tid = make_template(
            clean_db,
            description="Spotify",
            category="subscriptions",
            kind=ExpenseKind.recurring,
            subcategory=SubscriptionSubcategory.streaming,
            created_at=datetime(2026, 5, 1, 10, 0, tzinfo=UTC),
        )
        make_template(
            clean_db,
            description="Aluguel",
            category="housing",
            kind=ExpenseKind.recurring,
            subcategory=None,
            created_at=datetime(2026, 5, 1, 10, 0, tzinfo=UTC),
        )
        rule = _RULES["new_subscription"]
        triggers = rule.evaluate(clean_db, config=_config("new_subscription"), today=today)
        assert len(triggers) == 1
        t = triggers[0]
        assert t.dedup_key == tid
        assert t.payload["source"] == "template"
        assert t.payload["subcategory"] == SubscriptionSubcategory.streaming.value

    def test_fires_for_purchase_subscription_in_current_month(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        cid = make_card(clean_db, nickname="Nubank")
        pid = make_purchase(
            clean_db,
            card_id=cid,
            description="Netflix",
            purchase_date=date(2026, 5, 3),
            monthly_value=Decimal("39.90"),
            installments_total=1,
            first_installment_month="2026-05",
            last_installment_month="2026-05",
            subcategory=SubscriptionSubcategory.streaming,
        )
        rule = _RULES["new_subscription"]
        triggers = rule.evaluate(clean_db, config=_config("new_subscription"), today=today)
        assert len(triggers) == 1
        assert triggers[0].dedup_key == pid
        assert triggers[0].payload["source"] == "purchase"

    def test_does_not_fire_for_subscription_from_previous_month(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_template(
            clean_db,
            description="Spotify",
            category="subscriptions",
            kind=ExpenseKind.recurring,
            subcategory=SubscriptionSubcategory.streaming,
            created_at=datetime(2026, 4, 10, 10, 0, tzinfo=UTC),
        )
        rule = _RULES["new_subscription"]
        triggers = rule.evaluate(clean_db, config=_config("new_subscription"), today=today)
        assert triggers == []


# ---------------------------------------------------------------------------
# subscription_overlimit
# ---------------------------------------------------------------------------


class TestSubscriptionOverlimit:
    def test_does_not_fire_when_day_is_not_first(self, clean_db: Session) -> None:
        today = date(2026, 5, 2)
        for desc in ("Netflix", "HBO", "Disney+"):
            make_template(
                clean_db,
                description=desc,
                category="subscriptions",
                subcategory=SubscriptionSubcategory.streaming,
            )
        rule = _RULES["subscription_overlimit"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("subscription_overlimit", thresholds={"max_per_subcategory": 3}),
            today=today,
        )
        assert triggers == []

    def test_fires_on_day_one_when_over_limit(self, clean_db: Session) -> None:
        today = date(2026, 5, 1)
        for desc in ("Netflix", "HBO", "Disney+"):
            make_template(
                clean_db,
                description=desc,
                category="subscriptions",
                subcategory=SubscriptionSubcategory.streaming,
            )
        rule = _RULES["subscription_overlimit"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("subscription_overlimit", thresholds={"max_per_subcategory": 3}),
            today=today,
        )
        assert len(triggers) == 1
        t = triggers[0]
        assert t.dedup_key == f"2026-05:{SubscriptionSubcategory.streaming.value}"
        assert t.payload["count"] == 3
        assert t.payload["max_per_subcategory"] == 3
        assert len(t.payload["items"]) == 3

    def test_does_not_fire_below_limit(self, clean_db: Session) -> None:
        today = date(2026, 5, 1)
        for desc in ("Netflix", "HBO"):
            make_template(
                clean_db,
                description=desc,
                category="subscriptions",
                subcategory=SubscriptionSubcategory.streaming,
            )
        rule = _RULES["subscription_overlimit"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("subscription_overlimit", thresholds={"max_per_subcategory": 3}),
            today=today,
        )
        assert triggers == []


# ---------------------------------------------------------------------------
# installment_freed_next
# ---------------------------------------------------------------------------


class TestInstallmentFreedNext:
    def test_fires_when_installment_ends_this_month(self, clean_db: Session) -> None:
        today = date(2026, 5, 10)
        cid = make_card(clean_db, nickname="Nubank")
        pid = make_purchase(
            clean_db,
            card_id=cid,
            description="Notebook",
            purchase_date=date(2026, 1, 5),
            monthly_value=Decimal("500.00"),
            installments_total=5,
            first_installment_month="2026-01",
            last_installment_month="2026-05",
        )
        rule = _RULES["installment_freed_next"]
        triggers = rule.evaluate(clean_db, config=_config("installment_freed_next"), today=today)
        assert len(triggers) == 1
        t = triggers[0]
        assert t.dedup_key == pid
        assert t.payload["freed_from_month"] == "2026-06"
        assert Decimal(t.payload["monthly_value"]) == Decimal("500.00")
        assert t.payload["card_nickname"] == "Nubank"

    def test_skips_single_installment_purchase(self, clean_db: Session) -> None:
        today = date(2026, 5, 10)
        cid = make_card(clean_db, nickname="Nubank")
        make_purchase(
            clean_db,
            card_id=cid,
            description="Pão",
            purchase_date=date(2026, 5, 1),
            monthly_value=Decimal("20.00"),
            installments_total=1,
            first_installment_month="2026-05",
            last_installment_month="2026-05",
        )
        rule = _RULES["installment_freed_next"]
        triggers = rule.evaluate(clean_db, config=_config("installment_freed_next"), today=today)
        assert triggers == []


# ---------------------------------------------------------------------------
# surplus_streak
# ---------------------------------------------------------------------------


class TestSurplusStreak:
    def test_fires_when_last_n_months_positive(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        for ref in ("2026-02", "2026-03", "2026-04"):
            y, m = int(ref[:4]), int(ref[5:])
            make_bank_tx(
                clean_db,
                occurred_at=date(y, m, 5),
                value=Decimal("1000.00"),
                description="Salário",
                category=TransactionCategory.income.value,
            )
            make_bank_tx(
                clean_db,
                occurred_at=date(y, m, 20),
                value=Decimal("-300.00"),
                description="Conta",
                category=TransactionCategory.housing.value,
            )
        rule = _RULES["surplus_streak"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("surplus_streak", thresholds={"months": 3}),
            today=today,
        )
        assert len(triggers) == 1
        t = triggers[0]
        assert t.dedup_key == "2026-05"
        assert t.payload["months"] == 3
        assert len(t.payload["monthly_surpluses"]) == 3

    def test_does_not_fire_with_negative_month_in_streak(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        for ref, value in (("2026-02", 1000), ("2026-03", -200), ("2026-04", 1000)):
            y, m = int(ref[:4]), int(ref[5:])
            make_bank_tx(
                clean_db,
                occurred_at=date(y, m, 5),
                value=Decimal(str(value)),
                description="Tx",
                category=TransactionCategory.income.value
                if value > 0
                else TransactionCategory.housing.value,
            )
        rule = _RULES["surplus_streak"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("surplus_streak", thresholds={"months": 3}),
            today=today,
        )
        assert triggers == []


# ---------------------------------------------------------------------------
# commitment_ending
# ---------------------------------------------------------------------------


class TestCommitmentEnding:
    def test_fires_for_commitment_ending_within_window(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        cid = make_commitment(
            clean_db,
            description="Faculdade",
            monthly_value=Decimal("1500.00"),
            start_date=date(2024, 1, 1),
            end_date=date(2026, 7, 1),
        )
        rule = _RULES["commitment_ending"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("commitment_ending", thresholds={"months_ahead": 3}),
            today=today,
        )
        assert len(triggers) == 1
        t = triggers[0]
        assert t.dedup_key == cid
        assert t.payload["end_date"] == "2026-07-01"
        assert Decimal(t.payload["monthly_value"]) == Decimal("1500.00")

    def test_does_not_fire_for_commitment_outside_window(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_commitment(
            clean_db,
            description="Financiamento",
            monthly_value=Decimal("1500.00"),
            start_date=date(2024, 1, 1),
            end_date=date(2027, 1, 1),
        )
        rule = _RULES["commitment_ending"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("commitment_ending", thresholds={"months_ahead": 3}),
            today=today,
        )
        assert triggers == []

    def test_skips_commitment_without_end_date(self, clean_db: Session) -> None:
        today = date(2026, 5, 15)
        make_commitment(
            clean_db,
            description="Escola",
            monthly_value=Decimal("1500.00"),
            start_date=date(2024, 1, 1),
            end_date=None,
        )
        rule = _RULES["commitment_ending"]
        triggers = rule.evaluate(
            clean_db,
            config=_config("commitment_ending", thresholds={"months_ahead": 3}),
            today=today,
        )
        assert triggers == []


# ---------------------------------------------------------------------------
# invoice_closed
# ---------------------------------------------------------------------------


class TestInvoiceClosed:
    def test_fires_for_invoice_closed_today(self, clean_db: Session) -> None:
        today = date(2026, 5, 5)
        cid = make_card(clean_db, nickname="Nubank")
        iid = make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-05",
            closing_date=today,
            due_date=date(2026, 5, 12),
            total_value=Decimal("2500.00"),
            status=InvoiceStatus.closed,
        )
        rule = _RULES["invoice_closed"]
        triggers = rule.evaluate(clean_db, config=_config("invoice_closed"), today=today)
        assert len(triggers) == 1
        t = triggers[0]
        assert t.dedup_key == iid
        assert t.payload["card_id"] == cid
        assert t.payload["card_nickname"] == "Nubank"
        assert t.payload["closing_date"] == today.isoformat()
        assert t.payload["due_date"] == "2026-05-12"

    def test_skips_draft_invoice(self, clean_db: Session) -> None:
        today = date(2026, 5, 5)
        cid = make_card(clean_db, nickname="Nubank")
        make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-05",
            closing_date=today,
            due_date=date(2026, 5, 12),
            total_value=Decimal("2500.00"),
            status=InvoiceStatus.draft,
        )
        rule = _RULES["invoice_closed"]
        triggers = rule.evaluate(clean_db, config=_config("invoice_closed"), today=today)
        assert triggers == []

    def test_skips_invoice_closing_other_day(self, clean_db: Session) -> None:
        today = date(2026, 5, 5)
        cid = make_card(clean_db, nickname="Nubank")
        make_invoice(
            clean_db,
            card_id=cid,
            reference_month="2026-04",
            closing_date=date(2026, 4, 5),
            due_date=date(2026, 4, 12),
            total_value=Decimal("1000.00"),
            status=InvoiceStatus.closed,
        )
        rule = _RULES["invoice_closed"]
        triggers = rule.evaluate(clean_db, config=_config("invoice_closed"), today=today)
        assert triggers == []


# ---------------------------------------------------------------------------
# AlertTrigger contract
# ---------------------------------------------------------------------------


def test_alert_trigger_is_frozen_dataclass() -> None:
    t = AlertTrigger(alert_id="x", dedup_key="k", payload={"a": 1})
    with pytest.raises(Exception):
        t.alert_id = "y"  # type: ignore[misc]


def test_all_12_rules_registered() -> None:
    expected = {
        "low_balance",
        "overdue_unpaid",
        "invoice_above_average",
        "category_over_average",
        "idle_personal_spending",
        "new_subscription",
        "subscription_overlimit",
        "installment_freed_next",
        "surplus_streak",
        "commitment_ending",
        "bills_due_today",
        "invoice_closed",
    }
    assert set(_RULES.keys()) == expected
