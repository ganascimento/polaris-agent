from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base


class LocaleConfigModel(Base):
    __tablename__ = "locale_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1, server_default="1")
    locale: Mapped[str] = mapped_column(String(10), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )

    __table_args__ = (CheckConstraint("id = 1", name="ck_locale_config_singleton"),)
