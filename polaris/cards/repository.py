from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.cards.domain.invoice import Invoice
from polaris.cards.mapper import InvoiceMapper
from polaris.db.enums import InvoiceStatus
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel


class InvoiceRepository:
    def __init__(self, session: Session):
        self._session = session

    def list_draft_due_by(self, today: date) -> list[Invoice]:
        rows = self._session.scalars(
            select(CreditCardInvoiceModel)
            .where(CreditCardInvoiceModel.status == InvoiceStatus.draft)
            .where(CreditCardInvoiceModel.closing_date <= today)
            .order_by(CreditCardInvoiceModel.closing_date)
        ).all()
        return [InvoiceMapper.to_entity(row) for row in rows]

    def save(self, invoice: Invoice) -> Invoice:
        existing = self._session.get(CreditCardInvoiceModel, invoice.id)
        if existing is None:
            row = InvoiceMapper.to_model(invoice)
            self._session.add(row)
        else:
            InvoiceMapper.to_model(invoice, row=existing)
        self._session.flush()
        return invoice
