from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.cards.repository import InvoiceRepository
from polaris.infra.db.enums import InvoiceStatus
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.infra.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from tests.integration.cards.conftest import make_invoice_row, make_line_row


def test_list_draft_due_by_returns_only_due_drafts(
    integration_db_session: Session, card_id: str, ingestion_id: str
):
    due = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-03",
        closing_date=date(2026, 3, 25),
        due_date=date(2026, 4, 5),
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
        total_value=Decimal("999.99"),
    )
    integration_db_session.add_all([due, not_yet, already_closed])
    integration_db_session.flush()

    repo = InvoiceRepository(integration_db_session)
    invoices = repo.list_draft_due_by(date(2026, 4, 28))

    assert [inv.id for inv in invoices] == [due.id]
    assert isinstance(invoices[0], Invoice)
    assert invoices[0].status == InvoiceStatus.draft


def test_list_draft_due_by_orders_by_closing_date(
    integration_db_session: Session, card_id: str, ingestion_id: str
):
    later = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-04",
        closing_date=date(2026, 4, 20),
        due_date=date(2026, 5, 1),
    )
    earlier = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-03",
        closing_date=date(2026, 3, 20),
        due_date=date(2026, 4, 1),
    )
    integration_db_session.add_all([later, earlier])
    integration_db_session.flush()

    repo = InvoiceRepository(integration_db_session)
    invoices = repo.list_draft_due_by(date(2026, 4, 28))

    assert [inv.id for inv in invoices] == [earlier.id, later.id]


def test_to_entity_loads_lines_via_relationship(
    integration_db_session: Session, card_id: str, ingestion_id: str, purchase_id: str
):
    invoice_row = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-03",
        closing_date=date(2026, 3, 25),
        due_date=date(2026, 4, 5),
    )
    integration_db_session.add(invoice_row)
    integration_db_session.flush()
    integration_db_session.add_all(
        [
            make_line_row(
                invoice_id=invoice_row.id,
                purchase_id=purchase_id,
                installment=1,
                value=Decimal("100.00"),
                desc="line-A",
            ),
            make_line_row(
                invoice_id=invoice_row.id,
                purchase_id=purchase_id,
                installment=2,
                value=Decimal("50.50"),
                desc="line-B",
            ),
        ]
    )
    integration_db_session.flush()
    integration_db_session.expire_all()  # force re-fetch via mapper

    repo = InvoiceRepository(integration_db_session)
    invoices = repo.list_draft_due_by(date(2026, 4, 28))

    assert len(invoices) == 1
    invoice = invoices[0]
    assert len(invoice.lines) == 2
    assert all(isinstance(line, InvoiceLine) for line in invoice.lines)
    descriptions = sorted(line.raw_description for line in invoice.lines)
    assert descriptions == ["line-A", "line-B"]


def test_save_updates_columns_and_preserves_lines(
    integration_db_session: Session, card_id: str, ingestion_id: str, purchase_id: str
):
    invoice_row = make_invoice_row(
        card_id=card_id,
        ingestion_id=ingestion_id,
        reference_month="2026-03",
        closing_date=date(2026, 3, 25),
        due_date=date(2026, 4, 5),
    )
    integration_db_session.add(invoice_row)
    integration_db_session.flush()
    line = make_line_row(
        invoice_id=invoice_row.id,
        purchase_id=purchase_id,
        installment=1,
        value=Decimal("123.45"),
    )
    integration_db_session.add(line)
    integration_db_session.flush()
    original_ingested_at = invoice_row.ingested_at
    line_id = line.id

    repo = InvoiceRepository(integration_db_session)
    invoice = repo.list_draft_due_by(date(2026, 4, 28))[0]
    invoice.status = InvoiceStatus.closed
    invoice.total_value = Decimal("123.45")
    repo.save(invoice)

    integration_db_session.expire_all()
    persisted = integration_db_session.get(CreditCardInvoiceModel, invoice.id)
    assert persisted is not None
    assert persisted.status == InvoiceStatus.closed
    assert persisted.total_value == Decimal("123.45")
    assert persisted.ingested_at == original_ingested_at  # ignore_columns honored

    line_count = integration_db_session.scalar(
        select(CreditCardInvoiceLineModel.id).where(CreditCardInvoiceLineModel.id == line_id)
    )
    assert line_count == line_id  # line preserved across update


def test_save_creates_new_invoice_with_lines(
    integration_db_session: Session, card_id: str, ingestion_id: str, purchase_id: str
):
    from uuid import uuid4

    new_invoice = Invoice(
        id=str(uuid4()),
        card_id=card_id,
        reference_month="2026-06",
        closing_date=date(2026, 6, 25),
        due_date=date(2026, 7, 5),
        total_value=Decimal("0"),
        status=InvoiceStatus.draft,
        ingestion_id=ingestion_id,
        lines=[
            InvoiceLine(
                id=str(uuid4()),
                invoice_id="placeholder",
                purchase_id=purchase_id,
                installment_number=1,
                value=Decimal("80.00"),
                raw_description="new-line",
            ),
        ],
    )
    new_invoice.lines[0].invoice_id = new_invoice.id

    repo = InvoiceRepository(integration_db_session)
    repo.save(new_invoice)
    integration_db_session.expire_all()

    persisted = integration_db_session.get(CreditCardInvoiceModel, new_invoice.id)
    assert persisted is not None
    assert persisted.reference_month == "2026-06"
    assert len(persisted.lines) == 1
    assert persisted.lines[0].raw_description == "new-line"
