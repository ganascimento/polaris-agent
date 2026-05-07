from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base


class BankTransactionModel(Base):
    __tablename__ = "bank_transaction"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=False)
    raw_description: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    entry_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("fixed_expense_entry.id"), nullable=True
    )
    ingestion_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingestion_log.id"), nullable=False
    )

    __table_args__ = (
        Index(
            "uq_bank_transaction_external_id",
            "external_id",
            unique=True,
            sqlite_where=text("external_id IS NOT NULL"),
        ),
    )
