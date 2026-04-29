from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from polaris.db.enums import ExpenseKind, SubscriptionSubcategory
from polaris.expenses.domain.exceptions import (
    InvalidTemplateError,
    TemplateAlreadyActiveError,
    TemplateAlreadyDisabledError,
)


@dataclass
class FixedExpenseTemplate:
    id: str | None
    description: str
    category: str
    due_day: int
    default_value: Decimal
    kind: ExpenseKind
    subscription_subcategory: SubscriptionSubcategory | None
    commitment_id: str | None
    active: bool
    created_at: datetime | None
    disabled_at: datetime | None
    ingestion_id: str | None

    def __post_init__(self) -> None:
        if not self.description or not self.description.strip():
            raise InvalidTemplateError("description is required")
        self.description = self.description.strip()
        if not 1 <= self.due_day <= 31:
            raise InvalidTemplateError(
                f"due_day must be in 1..31, got {self.due_day}"
            )
        if self.default_value <= 0:
            raise InvalidTemplateError(
                f"default_value must be positive, got {self.default_value}"
            )
        if self.kind is ExpenseKind.long_term and self.commitment_id is None:
            raise InvalidTemplateError("long_term kind requires commitment_id")

    def disable(self, now: datetime) -> None:
        if not self.active:
            raise TemplateAlreadyDisabledError(self.description)
        self.active = False
        self.disabled_at = now

    def reactivate(self) -> None:
        if self.active:
            raise TemplateAlreadyActiveError(self.description)
        self.active = True
        self.disabled_at = None

    def update_default_value(self, new: Decimal) -> bool:
        if new == self.default_value:
            return False
        self.default_value = new
        return True
