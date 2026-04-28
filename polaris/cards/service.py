from datetime import date

from sqlalchemy.orm import Session

from polaris.cards.domain.invoice import Invoice
from polaris.cards.repository import InvoiceRepository


class CardsService:
    def __init__(self, session: Session):
        self._invoices = InvoiceRepository(session)

    def close_due_invoices(self, today: date) -> list[Invoice]:
        invoices = self._invoices.list_draft_due_by(today)
        for invoice in invoices:
            invoice.close(today)
            self._invoices.save(invoice)
        return invoices
