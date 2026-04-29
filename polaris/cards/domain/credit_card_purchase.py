from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from polaris.cards.domain.exceptions import InvalidPurchaseError
from polaris.classification.taxonomy import coerce_category
from polaris.db.enums import SubscriptionSubcategory


@dataclass
class CreditCardPurchase:
    id: str | None
    card_id: str
    description: str
    purchase_date: date
    total_value: Decimal
    monthly_value: Decimal
    installments_total: int
    first_installment_month: str
    last_installment_month: str
    subscription_subcategory: SubscriptionSubcategory | None
    category: str = "other"

    def __post_init__(self) -> None:
        if not self.description or not self.description.strip():
            raise InvalidPurchaseError("description is required")
        self.description = self.description.strip()
        if self.installments_total < 1:
            raise InvalidPurchaseError(
                f"installments_total must be >= 1, got {self.installments_total}"
            )
        if self.monthly_value <= 0:
            raise InvalidPurchaseError(f"monthly_value must be positive, got {self.monthly_value}")
        if self.total_value <= 0:
            raise InvalidPurchaseError(f"total_value must be positive, got {self.total_value}")
        if self.first_installment_month > self.last_installment_month:
            raise InvalidPurchaseError(
                f"first_installment_month {self.first_installment_month} > "
                f"last_installment_month {self.last_installment_month}"
            )
        coerce_category(self.category)

    def update_last_installment_month(self, new: str) -> bool:
        if new == self.last_installment_month:
            return False
        if new < self.first_installment_month:
            raise InvalidPurchaseError(
                f"last_installment_month {new} cannot be before "
                f"first {self.first_installment_month}"
            )
        self.last_installment_month = new
        return True
