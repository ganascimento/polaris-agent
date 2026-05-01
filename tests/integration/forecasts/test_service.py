"""Integration tests for ForecastsService — end-to-end with SQLite ephemeral."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.db.enums import (
    CreditCardBrand,
    ExpenseKind,
    IngestionStatus,
    InvoiceStatus,
)
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.forecasts.service import ForecastsService


def _new_id() -> str:
    return str(uuid4())


@pytest.fixture()
def ingestion_id(integration_db_session: Session) -> str:
    iid = _new_id()
    integration_db_session.add(
        IngestionLogModel(
            id=iid,
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status=IngestionStatus.ok,
        )
    )
    integration_db_session.flush()
    return iid


def _add_bank_tx(
    session,
    *,
    ingestion_id: str,
    occurred_at: datetime,
    value: str,
    category: str = "food",
    external_id: str | None = None,
) -> str:
    tid = _new_id()
    session.add(
        BankTransactionModel(
            id=tid,
            occurred_at=occurred_at,
            value=Decimal(value),
            description=f"tx-{tid[:6]}",
            raw_description="raw",
            category=category,
            external_id=external_id,
            ingestion_id=ingestion_id,
        )
    )
    session.flush()
    return tid


def _add_template(
    session, *, desc: str, value: str = "500", category: str = "housing", active: bool = True
) -> str:
    tid = _new_id()
    session.add(
        FixedExpenseTemplateModel(
            id=tid,
            description=desc,
            category=category,
            due_day=10,
            default_value=Decimal(value),
            kind=ExpenseKind.recurring,
            active=active,
        )
    )
    session.flush()
    return tid


def _add_entry(
    session,
    *,
    template_id: str,
    ref: str,
    due: date,
    value: str = "500",
    paid: bool = False,
    category: str = "housing",
) -> str:
    eid = _new_id()
    session.add(
        FixedExpenseEntryModel(
            id=eid,
            template_id=template_id,
            reference_month=ref,
            description="e",
            category=category,
            due_date=due,
            value=Decimal(value),
            paid=paid,
        )
    )
    session.flush()
    return eid


def _add_card(session, *, nickname: str = "Card") -> str:
    cid = _new_id()
    session.add(
        CreditCardModel(
            id=cid,
            nickname=nickname,
            brand=CreditCardBrand.visa,
            active=True,
        )
    )
    session.flush()
    return cid


def _add_invoice(
    session,
    *,
    card_id: str,
    ingestion_id: str,
    ref: str,
    total: str,
    due: date,
    status: InvoiceStatus = InvoiceStatus.draft,
) -> str:
    iid = _new_id()
    session.add(
        CreditCardInvoiceModel(
            id=iid,
            card_id=card_id,
            reference_month=ref,
            closing_date=due,
            due_date=due,
            total_value=Decimal(total),
            status=status,
            ingestion_id=ingestion_id,
        )
    )
    session.flush()
    return iid


def _add_purchase(
    session, *, card_id: str, monthly: str, first: str, last: str, total: int = 6
) -> str:
    pid = _new_id()
    session.add(
        CreditCardPurchaseModel(
            id=pid,
            card_id=card_id,
            description=f"P-{pid[:6]}",
            purchase_date=date(2026, 1, 10),
            total_value=Decimal(monthly) * total,
            monthly_value=Decimal(monthly),
            installments_total=total,
            first_installment_month=first,
            last_installment_month=last,
        )
    )
    session.flush()
    return pid


# ---------------------------------------------------------------------------
# forecast_month_close
# ---------------------------------------------------------------------------


def test_forecast_month_close_uses_bank_transaction_sum(
    integration_db_session: Session, ingestion_id: str
) -> None:
    _add_bank_tx(
        integration_db_session,
        ingestion_id=ingestion_id,
        occurred_at=datetime(2026, 4, 5, tzinfo=UTC),
        value="2000",  # inflow
    )
    _add_bank_tx(
        integration_db_session,
        ingestion_id=ingestion_id,
        occurred_at=datetime(2026, 4, 10, tzinfo=UTC),
        value="-300",
    )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.forecast_month_close(reference_date=date(2026, 4, 15))
    assert out.current_balance == Decimal("1700")


def test_forecast_month_close_subtracts_open_entries(
    integration_db_session: Session, ingestion_id: str
) -> None:
    _add_bank_tx(
        integration_db_session,
        ingestion_id=ingestion_id,
        occurred_at=datetime(2026, 4, 5, tzinfo=UTC),
        value="1000",
    )
    tpl = _add_template(integration_db_session, desc="Rent")
    _add_entry(
        integration_db_session,
        template_id=tpl,
        ref="2026-04",
        due=date(2026, 4, 20),
        value="500",
        paid=False,
    )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.forecast_month_close(reference_date=date(2026, 4, 10))
    assert out.outflows_remaining == Decimal("500")
    assert out.open_fixed_expenses_count == 1
    assert out.projected_balance_eom == Decimal("500")


def test_forecast_month_close_subtracts_draft_invoices_due_in_month(
    integration_db_session: Session, ingestion_id: str
) -> None:
    _add_bank_tx(
        integration_db_session,
        ingestion_id=ingestion_id,
        occurred_at=datetime(2026, 4, 5, tzinfo=UTC),
        value="2000",
    )
    cid = _add_card(integration_db_session)
    _add_invoice(
        integration_db_session,
        card_id=cid,
        ingestion_id=ingestion_id,
        ref="2026-04",
        total="800",
        due=date(2026, 4, 25),
    )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.forecast_month_close(reference_date=date(2026, 4, 10))
    assert out.expected_card_payments == Decimal("800")
    assert out.projected_balance_eom == Decimal("1200")


def test_forecast_month_close_skips_paid_entries(
    integration_db_session: Session, ingestion_id: str
) -> None:
    _add_bank_tx(
        integration_db_session,
        ingestion_id=ingestion_id,
        occurred_at=datetime(2026, 4, 5, tzinfo=UTC),
        value="1000",
    )
    tpl = _add_template(integration_db_session, desc="Rent")
    _add_entry(
        integration_db_session,
        template_id=tpl,
        ref="2026-04",
        due=date(2026, 4, 20),
        value="500",
        paid=True,
    )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.forecast_month_close(reference_date=date(2026, 4, 10))
    assert out.outflows_remaining == Decimal("0")


# ---------------------------------------------------------------------------
# forecast_card_freed
# ---------------------------------------------------------------------------


def test_forecast_card_freed_aggregates_by_month(
    integration_db_session: Session,
) -> None:
    cid = _add_card(integration_db_session)
    # Use a current month from "now"
    now_month = datetime.now(UTC).strftime("%Y-%m")
    yr, mo = now_month.split("-")
    next_yr = str(int(yr) + 1) if mo == "12" else yr
    next_mo = "01" if mo == "12" else f"{int(mo) + 1:02d}"
    after_yr = next_yr if next_mo != "12" else str(int(next_yr) + 1)
    after_mo = "01" if next_mo == "12" else f"{int(next_mo) + 1:02d}"

    _add_purchase(
        integration_db_session,
        card_id=cid,
        monthly="500",
        first=now_month,
        last=f"{next_yr}-{next_mo}",
    )
    _add_purchase(
        integration_db_session,
        card_id=cid,
        monthly="300",
        first=now_month,
        last=f"{after_yr}-{after_mo}",
    )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.forecast_card_freed(horizon_months=6)
    # total includes both purchases (within 6 months)
    assert out.total_freed == Decimal("800")


def test_forecast_card_freed_zero_when_no_active(
    integration_db_session: Session,
) -> None:
    svc = ForecastsService(integration_db_session)
    out = svc.forecast_card_freed(horizon_months=3)
    assert out.total_freed == Decimal("0")


# ---------------------------------------------------------------------------
# get_active_commitments
# ---------------------------------------------------------------------------


def test_get_active_commitments_filters_by_template_active(
    integration_db_session: Session,
) -> None:
    from polaris.db.enums import LongTermCategory
    from polaris.db.models.long_term_commitment import LongTermCommitmentModel

    cm_id = _new_id()
    integration_db_session.add(
        LongTermCommitmentModel(
            id=cm_id,
            description="Faculdade",
            category=LongTermCategory.education,
            monthly_value=Decimal("2000"),
            start_date=date(2026, 1, 1),
            end_date=date(2027, 12, 31),
            total_installments=24,
            remaining_installments=12,
        )
    )
    integration_db_session.flush()

    # Active template linked
    tpl_active = _new_id()
    integration_db_session.add(
        FixedExpenseTemplateModel(
            id=tpl_active,
            description="Faculdade",
            category="housing",
            due_day=10,
            default_value=Decimal("2000"),
            kind=ExpenseKind.long_term,
            commitment_id=cm_id,
            active=True,
        )
    )
    # Inactive template linked → should be excluded
    cm_id_2 = _new_id()
    integration_db_session.add(
        LongTermCommitmentModel(
            id=cm_id_2,
            description="Outro",
            category=LongTermCategory.financing,
            monthly_value=Decimal("100"),
            start_date=date(2026, 1, 1),
        )
    )
    tpl_inactive = _new_id()
    integration_db_session.add(
        FixedExpenseTemplateModel(
            id=tpl_inactive,
            description="Outro",
            category="housing",
            due_day=10,
            default_value=Decimal("100"),
            kind=ExpenseKind.long_term,
            commitment_id=cm_id_2,
            active=False,
        )
    )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.list_active_commitments(today=date(2026, 4, 15))
    descs = [c["description"] for c in out]
    assert "Faculdade" in descs
    assert "Outro" not in descs


# ---------------------------------------------------------------------------
# compare_months
# ---------------------------------------------------------------------------


def test_compare_months_3_months(integration_db_session: Session, ingestion_id: str) -> None:
    for month, value in [("2026-04", "-1500"), ("2026-03", "-1000"), ("2026-02", "-1200")]:
        y, m = month.split("-")
        _add_bank_tx(
            integration_db_session,
            ingestion_id=ingestion_id,
            occurred_at=datetime(int(y), int(m), 15, tzinfo=UTC),
            value=value,
            category="food",
        )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    out = svc.compare_months_report(reference_months=["2026-04", "2026-03", "2026-02"])
    assert out.months["2026-04"].total_outflows == Decimal("1500")
    assert out.deltas["2026-04_vs_2026-03"].total_delta == Decimal("500")


# ---------------------------------------------------------------------------
# detect_patterns
# ---------------------------------------------------------------------------


def test_detect_patterns_category_above_average(
    integration_db_session: Session, ingestion_id: str
) -> None:
    # Current month: 1500 in food
    # Previous 3 months: 1100 each
    _add_bank_tx(
        integration_db_session,
        ingestion_id=ingestion_id,
        occurred_at=datetime(2026, 4, 15, tzinfo=UTC),
        value="-1500",
        category="food",
    )
    for m in [1, 2, 3]:
        _add_bank_tx(
            integration_db_session,
            ingestion_id=ingestion_id,
            occurred_at=datetime(2026, m, 15, tzinfo=UTC),
            value="-1100",
            category="food",
        )
    integration_db_session.flush()

    svc = ForecastsService(integration_db_session)
    insights = svc.detect_patterns_report(reference_month="2026-04")
    assert any(i.type == "category_above_average" and i.category == "food" for i in insights)


def test_detect_patterns_no_signals_returns_empty(
    integration_db_session: Session,
) -> None:
    svc = ForecastsService(integration_db_session)
    insights = svc.detect_patterns_report(reference_month="2026-04")
    assert insights == []
