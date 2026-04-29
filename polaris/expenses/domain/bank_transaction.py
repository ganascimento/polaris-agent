from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from polaris.expenses.domain.exceptions import (
    InvalidBankTransactionError,
    TransactionAlreadyAssignedError,
)


@dataclass
class BankTransaction:
    id: str | None
    occurred_at: datetime
    value: Decimal
    description: str
    raw_description: str
    category: str
    external_id: str | None
    entry_id: str | None
    ingestion_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.occurred_at, datetime):
            raise InvalidBankTransactionError("occurred_at must be a datetime")
        if self.value == 0:
            raise InvalidBankTransactionError("value must be non-zero")
        if not self.description or not self.description.strip():
            raise InvalidBankTransactionError("description is required")
        self.description = self.description.strip()
        if self.external_id is not None:
            stripped = self.external_id.strip()
            self.external_id = stripped if stripped else None

    def is_outflow(self) -> bool:
        return self.value < 0

    def assign_to_entry(self, entry_id: str) -> None:
        if self.entry_id is not None and self.entry_id != entry_id:
            raise TransactionAlreadyAssignedError(self.entry_id, entry_id)
        self.entry_id = entry_id

    def update_status(
        self, value: Decimal | None = None, description: str | None = None
    ) -> bool:
        changed = False
        if value is not None and value != self.value:
            if value == 0:
                raise InvalidBankTransactionError("value must be non-zero")
            self.value = value
            changed = True
        if description is not None:
            stripped = description.strip()
            if not stripped:
                raise InvalidBankTransactionError("description is required")
            if stripped != self.description:
                self.description = stripped
                changed = True
        return changed
