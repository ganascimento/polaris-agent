"""Shared helpers for alerts/ integration tests."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from polaris.alerts.service import AlertConfigService
from polaris.infra.db.enums import (
    CreditCardBrand,
    ExpenseKind,
    IngestionStatus,
    InvoiceStatus,
    LongTermCategory,
    SubscriptionSubcategory,
)
from polaris.infra.db.models.bank_transaction import BankTransactionModel
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.infra.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.infra.db.models.ingestion_log import IngestionLogModel
from polaris.infra.db.models.long_term_commitment import LongTermCommitmentModel


def _new_id() -> str:
    return str(uuid4())


def wipe_all(session: Session) -> None:
    for table in (
        "bank_transaction",
        "fixed_expense_entry",
        "fixed_expense_template",
        "credit_card_invoice_line",
        "credit_card_invoice",
        "credit_card_purchase",
        "credit_card",
        "long_term_commitment",
        "alert_history",
        "alert_config",
        "ingestion_log",
    ):
        session.execute(text(f"DELETE FROM {table}"))
    session.flush()


@pytest.fixture()
def clean_db(integration_db_session: Session) -> Session:
    wipe_all(integration_db_session)
    return integration_db_session


@pytest.fixture()
def seeded_config(clean_db: Session) -> Session:
    AlertConfigService(clean_db).bootstrap_defaults()
    clean_db.flush()
    return clean_db


def make_ingestion(session: Session) -> str:
    iid = _new_id()
    session.add(
        IngestionLogModel(
            id=iid,
            uploaded_file_ref="test",
            llm_model="m",
            raw_llm_response="",
            validation_status=IngestionStatus.ok,
        )
    )
    session.flush()
    return iid


def make_card(
    session: Session,
    *,
    nickname: str = "Test Card",
    last_four: str | None = None,
    closing_day: int | None = 5,
) -> str:
    cid = _new_id()
    session.add(
        CreditCardModel(
            id=cid,
            nickname=nickname,
            last_four_digits=last_four,
            brand=CreditCardBrand.other,
            closing_day=closing_day,
            active=True,
        )
    )
    session.flush()
    return cid


def make_invoice(
    session: Session,
    *,
    card_id: str,
    reference_month: str,
    closing_date: date,
    due_date: date,
    total_value: Decimal,
    status: InvoiceStatus = InvoiceStatus.closed,
    ingestion_id: str | None = None,
) -> str:
    if ingestion_id is None:
        ingestion_id = make_ingestion(session)
    iid = _new_id()
    session.add(
        CreditCardInvoiceModel(
            id=iid,
            card_id=card_id,
            reference_month=reference_month,
            closing_date=closing_date,
            due_date=due_date,
            total_value=total_value,
            status=status,
            ingestion_id=ingestion_id,
        )
    )
    session.flush()
    return iid


def make_purchase(
    session: Session,
    *,
    card_id: str,
    description: str,
    purchase_date: date,
    monthly_value: Decimal,
    installments_total: int,
    first_installment_month: str,
    last_installment_month: str,
    subcategory: SubscriptionSubcategory | None = None,
) -> str:
    pid = _new_id()
    session.add(
        CreditCardPurchaseModel(
            id=pid,
            card_id=card_id,
            description=description,
            purchase_date=purchase_date,
            total_value=monthly_value * installments_total,
            monthly_value=monthly_value,
            installments_total=installments_total,
            first_installment_month=first_installment_month,
            last_installment_month=last_installment_month,
            subscription_subcategory=subcategory,
        )
    )
    session.flush()
    return pid


def make_template(
    session: Session,
    *,
    description: str,
    category: str = "housing",
    due_day: int = 5,
    default_value: Decimal = Decimal("100.00"),
    kind: ExpenseKind = ExpenseKind.recurring,
    subcategory: SubscriptionSubcategory | None = None,
    active: bool = True,
    created_at: datetime | None = None,
) -> str:
    tid = _new_id()
    row = FixedExpenseTemplateModel(
        id=tid,
        description=description,
        category=category,
        due_day=due_day,
        default_value=default_value,
        kind=kind,
        subscription_subcategory=subcategory,
        active=active,
    )
    if created_at is not None:
        row.created_at = created_at
    session.add(row)
    session.flush()
    return tid


def make_entry(
    session: Session,
    *,
    template_id: str | None,
    reference_month: str,
    description: str,
    category: str,
    due_date: date,
    value: Decimal,
    paid: bool = False,
) -> str:
    eid = _new_id()
    session.add(
        FixedExpenseEntryModel(
            id=eid,
            template_id=template_id,
            reference_month=reference_month,
            description=description,
            category=category,
            due_date=due_date,
            value=value,
            paid=paid,
        )
    )
    session.flush()
    return eid


def make_bank_tx(
    session: Session,
    *,
    occurred_at: date | datetime,
    value: Decimal,
    description: str,
    category: str,
    ingestion_id: str | None = None,
) -> str:
    if ingestion_id is None:
        ingestion_id = make_ingestion(session)
    tid = _new_id()
    if isinstance(occurred_at, date) and not isinstance(occurred_at, datetime):
        occurred_at = datetime.combine(occurred_at, time(12, 0), tzinfo=UTC)
    session.add(
        BankTransactionModel(
            id=tid,
            occurred_at=occurred_at,
            value=value,
            description=description,
            raw_description=description,
            category=category,
            ingestion_id=ingestion_id,
        )
    )
    session.flush()
    return tid


def make_commitment(
    session: Session,
    *,
    description: str,
    monthly_value: Decimal,
    start_date: date,
    end_date: date | None,
    category: LongTermCategory = LongTermCategory.financing,
) -> str:
    cid = _new_id()
    session.add(
        LongTermCommitmentModel(
            id=cid,
            description=description,
            category=category,
            monthly_value=monthly_value,
            total_value=None,
            start_date=start_date,
            end_date=end_date,
            total_installments=None,
            remaining_installments=None,
        )
    )
    session.flush()
    return cid


__all__ = [
    "clean_db",
    "make_bank_tx",
    "make_card",
    "make_commitment",
    "make_entry",
    "make_ingestion",
    "make_invoice",
    "make_purchase",
    "make_template",
    "seeded_config",
    "timedelta",
    "wipe_all",
]
