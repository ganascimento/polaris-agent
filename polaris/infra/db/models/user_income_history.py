from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, Index, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base


class UserIncomeHistoryModel(Base):
    __tablename__ = "user_income_history"
    __table_args__ = (
        Index(
            "ix_user_income_history_user_effective",
            "telegram_user_id",
            "effective_date",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    monthly_income: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    income_source: Mapped[str] = mapped_column(
        String, nullable=False, default="user_declared", server_default="user_declared"
    )
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )
