from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, func
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column

from polaris.infra.db.base import Base
from polaris.infra.db.enums import ConversationState


class ConversationSessionModel(Base):
    __tablename__ = "conversation_session"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    state: Mapped[ConversationState] = mapped_column(
        SQLEnum(ConversationState, name="conversation_state"),
        nullable=False,
        default=ConversationState.idle,
        server_default=ConversationState.idle.value,
    )
    state_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    recent_exchanges: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    state_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
