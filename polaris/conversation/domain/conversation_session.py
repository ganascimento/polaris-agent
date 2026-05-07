from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from polaris.conversation.domain.exceptions import InvalidConversationStateError
from polaris.infra.db.enums import ConversationState

STATE_TTL = timedelta(minutes=30)
RECENT_EXCHANGES_TTL = timedelta(hours=2)
DEBATE_MAX_DURATION = timedelta(hours=24)
MAX_RECENT_EXCHANGES = 10


@dataclass(frozen=True)
class Exchange:
    user: str
    bot: str
    ts: datetime


@dataclass
class ConversationSession:
    telegram_user_id: int
    state: ConversationState
    state_payload: dict | None
    recent_exchanges: list = field(default_factory=list)
    state_updated_at: datetime | None = None
    last_message_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.state != ConversationState.idle and self.state_payload is None:
            raise InvalidConversationStateError(
                f"state={self.state.value} requires non-null state_payload"
            )

    def transition_to(
        self,
        state: ConversationState,
        payload: dict[str, Any] | None,
        *,
        now: datetime,
    ) -> None:
        if state != ConversationState.idle and payload is None:
            raise InvalidConversationStateError(f"state={state.value} requires non-null payload")
        self.state = state
        self.state_payload = payload
        self.state_updated_at = now
        self.last_message_at = now

    def reset_to_idle(self, *, now: datetime) -> None:
        self.transition_to(ConversationState.idle, None, now=now)

    def append_exchange(self, user: str, bot: str, *, now: datetime) -> None:
        self.recent_exchanges.append(Exchange(user=user, bot=bot, ts=now))
        if len(self.recent_exchanges) > MAX_RECENT_EXCHANGES:
            drop = len(self.recent_exchanges) - MAX_RECENT_EXCHANGES
            self.recent_exchanges = self.recent_exchanges[drop:]
        self.last_message_at = now

    def is_state_expired(self, *, now: datetime, ttl: timedelta = STATE_TTL) -> bool:
        if self.state == ConversationState.idle:
            return False
        if self.state_updated_at is None:
            return False
        updated = self.state_updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        return (now - updated) > ttl

    def is_recent_exchanges_expired(
        self, *, now: datetime, ttl: timedelta = RECENT_EXCHANGES_TTL
    ) -> bool:
        if self.last_message_at is None:
            return True
        last = self.last_message_at
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        return (now - last) > ttl
