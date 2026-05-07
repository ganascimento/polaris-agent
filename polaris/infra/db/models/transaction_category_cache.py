from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import CategoryCacheSource


class TransactionCategoryCacheModel(Base):
    __tablename__ = "transaction_category_cache"

    description_normalized: Mapped[str] = mapped_column(String, primary_key=True)
    category: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[CategoryCacheSource] = mapped_column(
        SQLEnum(CategoryCacheSource, name="category_cache_source"), nullable=False
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )
