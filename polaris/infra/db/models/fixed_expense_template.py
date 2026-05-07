from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import ExpenseKind, SubscriptionSubcategory


class FixedExpenseTemplateModel(Base):
    __tablename__ = "fixed_expense_template"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    description: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    due_day: Mapped[int] = mapped_column(Integer, nullable=False)
    default_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    kind: Mapped[ExpenseKind] = mapped_column(
        SQLEnum(ExpenseKind, name="expense_kind"), nullable=False
    )
    subscription_subcategory: Mapped[SubscriptionSubcategory | None] = mapped_column(
        SQLEnum(SubscriptionSubcategory, name="subscription_subcategory"), nullable=True
    )
    commitment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("long_term_commitment.id"), nullable=True
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingestion_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ingestion_log.id"), nullable=True
    )

    __table_args__ = (
        Index(
            "uq_fixed_expense_template_description_lower",
            func.lower(text("description")),
            unique=True,
        ),
    )
