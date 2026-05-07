from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Date, Index, Integer, Numeric, String, func, text
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import LongTermCategory


class LongTermCommitmentModel(Base):
    __tablename__ = "long_term_commitment"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    description: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[LongTermCategory] = mapped_column(
        SQLEnum(LongTermCategory, name="long_term_category"), nullable=False
    )
    total_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    monthly_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    total_installments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    remaining_installments: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        Index(
            "uq_long_term_commitment_description_lower",
            func.lower(text("description")),
            unique=True,
        ),
    )
