from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, UniqueConstraint, func
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from polaris.infra.db.base import Base
from polaris.infra.db.enums import InvoiceStatus


class CreditCardInvoiceModel(Base):
    __tablename__ = "credit_card_invoice"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("credit_card.id"), nullable=False)
    reference_month: Mapped[str] = mapped_column(String(7), nullable=False)
    closing_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[InvoiceStatus] = mapped_column(
        SQLEnum(InvoiceStatus, name="invoice_status"),
        nullable=False,
        default=InvoiceStatus.draft,
        server_default=InvoiceStatus.draft.value,
    )
    ingestion_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingestion_log.id"), nullable=False
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )

    lines: Mapped[list["CreditCardInvoiceLineModel"]] = relationship(  # noqa: F821
        back_populates="invoice",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        UniqueConstraint("card_id", "reference_month", name="uq_credit_card_invoice_card_month"),
    )
