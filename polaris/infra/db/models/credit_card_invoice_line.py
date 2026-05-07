from decimal import Decimal
from uuid import uuid4

from sqlalchemy import ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from polaris.infra.db.base import Base


class CreditCardInvoiceLineModel(Base):
    __tablename__ = "credit_card_invoice_line"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    invoice_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("credit_card_invoice.id"), nullable=False
    )
    purchase_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("credit_card_purchase.id"), nullable=False
    )
    installment_number: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    raw_description: Mapped[str] = mapped_column(String, nullable=False)

    invoice: Mapped["CreditCardInvoiceModel"] = relationship(  # noqa: F821
        back_populates="lines"
    )

    __table_args__ = (
        UniqueConstraint(
            "invoice_id",
            "purchase_id",
            "installment_number",
            name="uq_credit_card_invoice_line_unique",
        ),
    )
