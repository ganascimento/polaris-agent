from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Date, ForeignKey, Index, Integer, Numeric, String, func, text
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import SubscriptionSubcategory


class CreditCardPurchaseModel(Base):
    __tablename__ = "credit_card_purchase"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("credit_card.id"), nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=False)
    purchase_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    monthly_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    installments_total: Mapped[int] = mapped_column(Integer, nullable=False)
    first_installment_month: Mapped[str] = mapped_column(String(7), nullable=False)
    last_installment_month: Mapped[str] = mapped_column(String(7), nullable=False)
    category: Mapped[str] = mapped_column(
        String, nullable=False, default="other", server_default="other"
    )
    subscription_subcategory: Mapped[SubscriptionSubcategory | None] = mapped_column(
        SQLEnum(SubscriptionSubcategory, name="subscription_subcategory"), nullable=True
    )

    __table_args__ = (
        Index(
            "uq_credit_card_purchase_match",
            "card_id",
            func.lower(text("description")),
            "installments_total",
            "first_installment_month",
            unique=True,
        ),
    )
