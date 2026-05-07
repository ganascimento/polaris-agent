from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from polaris.cards.domain.exceptions import (
    InvoiceAlreadyClosedError,
    InvoiceNotReadyToCloseError,
)
from polaris.infra.db.enums import InvoiceStatus


@dataclass
class InvoiceLine:
    id: str
    invoice_id: str
    purchase_id: str
    installment_number: int
    value: Decimal
    raw_description: str


@dataclass
class Invoice:
    id: str
    card_id: str
    reference_month: str
    closing_date: date
    due_date: date
    total_value: Decimal
    status: InvoiceStatus
    ingestion_id: str
    lines: list[InvoiceLine] = field(default_factory=list)

    def close(self, today: date) -> None:
        if self.status != InvoiceStatus.draft:
            raise InvoiceAlreadyClosedError(self.id)
        if self.closing_date > today:
            raise InvoiceNotReadyToCloseError(
                self.id, self.closing_date.isoformat(), today.isoformat()
            )
        self.status = InvoiceStatus.closed
        self.total_value = sum((line.value for line in self.lines), start=Decimal("0"))

    def is_overdue(self, today: date) -> bool:
        return self.status == InvoiceStatus.closed and today > self.due_date

    def can_accept_purchase(self) -> bool:
        return self.status == InvoiceStatus.draft
