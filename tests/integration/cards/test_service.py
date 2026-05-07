from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from polaris.cards.service import CardsService
from polaris.infra.db.enums import InvoiceStatus
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from tests.integration.cards.conftest import make_invoice_row, make_line_row


def test_close_due_invoices_e2e(
    integration_db_session: Session, card_id: str, ingestion_id: str, purchase_id: str
):
    due_with_lines = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-03",
        closing_date=date(2026, 3, 25),
        due_date=date(2026, 4, 5),
    )
    due_no_lines = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-04",
        closing_date=date(2026, 4, 25),
        due_date=date(2026, 5, 5),
    )
    not_yet = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-05",
        closing_date=date(2026, 5, 25),
        due_date=date(2026, 6, 5),
    )
    already_closed = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-02",
        closing_date=date(2026, 2, 25),
        due_date=date(2026, 3, 5),
        status=InvoiceStatus.closed,
        total_value=Decimal("777.00"),
    )
    integration_db_session.add_all([due_with_lines, due_no_lines, not_yet, already_closed])
    integration_db_session.flush()

    integration_db_session.add_all(
        [
            make_line_row(
                invoice_id=due_with_lines.id,
                purchase_id=purchase_id,
                installment=1,
                value=Decimal("60.00"),
            ),
            make_line_row(
                invoice_id=due_with_lines.id,
                purchase_id=purchase_id,
                installment=2,
                value=Decimal("40.00"),
            ),
        ]
    )
    integration_db_session.flush()

    closed = CardsService(integration_db_session).close_due_invoices(date(2026, 4, 28))

    closed_ids = {inv.id for inv in closed}
    assert closed_ids == {due_with_lines.id, due_no_lines.id}
    assert all(inv.status == InvoiceStatus.closed for inv in closed)

    integration_db_session.expire_all()

    p_with_lines = integration_db_session.get(CreditCardInvoiceModel, due_with_lines.id)
    assert p_with_lines.status == InvoiceStatus.closed
    assert p_with_lines.total_value == Decimal("100.00")

    p_no_lines = integration_db_session.get(CreditCardInvoiceModel, due_no_lines.id)
    assert p_no_lines.status == InvoiceStatus.closed
    assert p_no_lines.total_value == Decimal("0")

    p_not_yet = integration_db_session.get(CreditCardInvoiceModel, not_yet.id)
    assert p_not_yet.status == InvoiceStatus.draft

    p_already = integration_db_session.get(CreditCardInvoiceModel, already_closed.id)
    assert p_already.status == InvoiceStatus.closed
    assert p_already.total_value == Decimal("777.00")  # untouched


def test_close_due_invoices_empty_when_nothing_due(
    integration_db_session: Session, card_id: str, ingestion_id: str
):
    integration_db_session.add(
        make_invoice_row(
            card_id=card_id,
            ingestion_id=ingestion_id,
            reference_month="2026-05",
            closing_date=date(2026, 5, 25),
            due_date=date(2026, 6, 5),
        )
    )
    integration_db_session.flush()

    closed = CardsService(integration_db_session).close_due_invoices(date(2026, 4, 28))
    assert closed == []
