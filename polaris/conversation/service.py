from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from polaris.conversation.domain.conversation_session import (
    ConversationSession,
    Exchange,
)
from polaris.conversation.repository import ConversationSessionRepository
from polaris.infra.db.enums import ConversationState


class ConversationSessionService:
    def __init__(self, session: Session) -> None:
        self._repo = ConversationSessionRepository(session)

    def get_or_create(self, telegram_user_id: int, *, now: datetime) -> ConversationSession:
        existing = self._repo.find_by_user(telegram_user_id)
        if existing is not None:
            return existing
        created = ConversationSession(
            telegram_user_id=telegram_user_id,
            state=ConversationState.idle,
            state_payload=None,
            recent_exchanges=[],
            state_updated_at=now,
            last_message_at=now,
        )
        return self._repo.save(created)

    def set_state(
        self,
        telegram_user_id: int,
        *,
        state: ConversationState,
        payload: dict[str, Any] | None,
        now: datetime,
    ) -> ConversationSession:
        entity = self.get_or_create(telegram_user_id, now=now)
        entity.transition_to(state, payload, now=now)
        return self._repo.save(entity)

    def reset_to_idle(self, telegram_user_id: int, *, now: datetime) -> ConversationSession:
        return self.set_state(telegram_user_id, state=ConversationState.idle, payload=None, now=now)

    def append_exchange(
        self,
        telegram_user_id: int,
        *,
        user: str,
        bot: str,
        now: datetime,
    ) -> ConversationSession:
        entity = self.get_or_create(telegram_user_id, now=now)
        entity.append_exchange(user, bot, now=now)
        return self._repo.save(entity)

    def find_active_state(
        self, telegram_user_id: int, *, now: datetime
    ) -> ConversationSession | None:
        entity = self._repo.find_by_user(telegram_user_id)
        if entity is None or entity.state == ConversationState.idle:
            return None
        if entity.is_state_expired(now=now):
            return None
        return entity

    def find_active_recent_exchanges(
        self, telegram_user_id: int, *, now: datetime
    ) -> list[Exchange]:
        entity = self._repo.find_by_user(telegram_user_id)
        if entity is None:
            return []
        if entity.is_recent_exchanges_expired(now=now):
            return []
        return entity.recent_exchanges
