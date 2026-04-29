import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from polaris.expenses.domain.exceptions import InvalidFixedExpenseEntryError

_REFERENCE_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


@dataclass
class FixedExpenseEntry:
    id: str | None
    template_id: str | None
    reference_month: str
    description: str
    category: str
    due_date: date
    value: Decimal
    paid: bool
    paid_at: datetime | None

    def __post_init__(self) -> None:
        if not self.description or not self.description.strip():
            raise InvalidFixedExpenseEntryError("description is required")
        self.description = self.description.strip()
        if self.value <= 0:
            raise InvalidFixedExpenseEntryError(
                f"value must be positive, got {self.value}"
            )
        if not _REFERENCE_MONTH_RE.match(self.reference_month):
            raise InvalidFixedExpenseEntryError(
                f"reference_month must match YYYY-MM, got {self.reference_month!r}"
            )

    def mark_paid(self, at: datetime) -> bool:
        """Idempotent — returns True only when state actually changes."""
        if self.paid:
            return False
        self.paid = True
        self.paid_at = at
        return True

    def unmark(self) -> None:
        if not self.paid:
            raise InvalidFixedExpenseEntryError("entry is not marked as paid")
        self.paid = False
        self.paid_at = None
