from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base


class FixedExpenseEntryModel(Base):
    __tablename__ = "fixed_expense_entry"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    template_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("fixed_expense_template.id"), nullable=True
    )
    reference_month: Mapped[str] = mapped_column(String(7), nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_fixed_expense_entry_template_month",
            "template_id",
            "reference_month",
            unique=True,
            sqlite_where=text("template_id IS NOT NULL"),
        ),
    )
