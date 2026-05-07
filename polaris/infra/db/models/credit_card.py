from uuid import uuid4

from sqlalchemy import Boolean, Index, Integer, String, UniqueConstraint, text
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import CreditCardBrand


class CreditCardModel(Base):
    __tablename__ = "credit_card"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    nickname: Mapped[str] = mapped_column(String, nullable=False)
    last_four_digits: Mapped[str | None] = mapped_column(String(4), nullable=True)
    brand: Mapped[CreditCardBrand] = mapped_column(
        SQLEnum(CreditCardBrand, name="credit_card_brand"), nullable=False
    )
    closing_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")

    __table_args__ = (
        UniqueConstraint("nickname", name="uq_credit_card_nickname"),
        Index(
            "uq_credit_card_last_four",
            "last_four_digits",
            unique=True,
            sqlite_where=text("last_four_digits IS NOT NULL"),
        ),
    )
