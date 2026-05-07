"""Helpers for cards/ integration tests — fabricar parent rows mínimas."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.infra.db.enums import CreditCardBrand, IngestionStatus, InvoiceStatus
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.infra.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.infra.db.models.ingestion_log import IngestionLogModel


def _new_id() -> str:
    return str(uuid4())


@pytest.fixture()
def card_id(integration_db_session: Session) -> str:
    cid = _new_id()
    integration_db_session.add(
        CreditCardModel(
            id=cid,
            nickname=f"Card-{cid[:6]}",
            brand=CreditCardBrand.other,
            active=True,
        )
    )
    integration_db_session.flush()
    return cid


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


@pytest.fixture()
def purchase_id(integration_db_session: Session, card_id: str) -> str:
    pid = _new_id()
    integration_db_session.add(
        CreditCardPurchaseModel(
            id=pid,
            card_id=card_id,
            description=f"purchase-{pid[:6]}",
            purchase_date=date(2026, 4, 10),
            total_value=Decimal("100.00"),
            monthly_value=Decimal("100.00"),
            installments_total=1,
            first_installment_month="2026-04",
            last_installment_month="2026-04",
        )
    )
    integration_db_session.flush()
    return pid


def make_invoice_row(
    *,
    card_id: str,
    ingestion_id: str,
    reference_month: str,
    closing_date: date,
    due_date: date,
    status: InvoiceStatus = InvoiceStatus.draft,
    total_value: Decimal = Decimal("0"),
) -> CreditCardInvoiceModel:
    return CreditCardInvoiceModel(
        id=_new_id(),
        card_id=card_id,
        reference_month=reference_month,
        closing_date=closing_date,
        due_date=due_date,
        total_value=total_value,
        status=status,
        ingestion_id=ingestion_id,
    )


def make_line_row(
    *, invoice_id: str, purchase_id: str, installment: int, value: Decimal, desc: str = "x"
) -> CreditCardInvoiceLineModel:
    return CreditCardInvoiceLineModel(
        id=_new_id(),
        invoice_id=invoice_id,
        purchase_id=purchase_id,
        installment_number=installment,
        value=value,
        raw_description=desc,
    )


__all__ = ["card_id", "ingestion_id", "make_invoice_row", "make_line_row", "purchase_id"]


# Re-export so tests in this package can use marker-aware datetime if needed
_DATETIME = datetime
