from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, BigInteger, DateTime, Index, String, func, text
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import DebateStatus


class DebateSessionModel(Base):
    __tablename__ = "debate_session"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    snapshot_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    r1_messages: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    r2_messages: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    r3_messages: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    verdict_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    pending_question: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[DebateStatus] = mapped_column(
        SQLEnum(DebateStatus, name="debate_status"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )

    __table_args__ = (
        Index(
            "uq_debate_session_paused_user",
            "telegram_user_id",
            unique=True,
            sqlite_where=text("status = 'paused_awaiting_user'"),
        ),
    )
