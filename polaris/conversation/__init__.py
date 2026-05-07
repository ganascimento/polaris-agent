"""Conversation slice — state machine + sliding window.

Module-level functions are thin wrappers over `ConversationSessionService`,
preserved for legacy call sites (feature 25 bot handlers). New code should
use `ConversationSessionService` directly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from polaris.conversation.domain.conversation_session import (
    DEBATE_MAX_DURATION,
    MAX_RECENT_EXCHANGES,
    RECENT_EXCHANGES_TTL,
    STATE_TTL,
    ConversationSession,
    Exchange,
)
from polaris.conversation.domain.exceptions import (
    ConversationDomainError,
    InvalidConversationStateError,
)
from polaris.conversation.orchestrator import (
    BudgetExceededInOrchestratorError,
    OrchestratorError,
    TooManyToolErrorsError,
    run_orchestrator,
)
from polaris.conversation.repository import ConversationSessionRepository
from polaris.conversation.service import ConversationSessionService
from polaris.conversation.tool_group_cache import (
    TOOL_GROUP_CACHE_TTL,
    VALID_TOOL_GROUPS,
    clear_cached_group,
    get_cached_group,
    set_cached_group,
)
from polaris.infra.db.enums import ConversationState
from polaris.infra.db.models.conversation_session import ConversationSessionModel

DEFAULT_TTL = STATE_TTL


def get_or_create_session(session: Session, telegram_user_id: int) -> ConversationSessionModel:
    now = datetime.now(UTC)
    ConversationSessionService(session).get_or_create(telegram_user_id, now=now)
    row = session.get(ConversationSessionModel, telegram_user_id)
    assert row is not None
    return row


def set_state(
    session: Session,
    telegram_user_id: int,
    *,
    state: ConversationState,
    payload: dict[str, Any] | None,
    now: datetime | None = None,
) -> None:
    effective_now = now or datetime.now(UTC)
    ConversationSessionService(session).set_state(
        telegram_user_id, state=state, payload=payload, now=effective_now
    )


def reset_to_idle(session: Session, telegram_user_id: int, *, now: datetime | None = None) -> None:
    effective_now = now or datetime.now(UTC)
    ConversationSessionService(session).reset_to_idle(telegram_user_id, now=effective_now)


def is_expired(
    row: ConversationSessionModel,
    *,
    now: datetime | None = None,
    ttl: timedelta = DEFAULT_TTL,
) -> bool:
    if row.state == ConversationState.idle:
        return False
    effective_now = now or datetime.now(UTC)
    updated = row.state_updated_at
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    return (effective_now - updated) > ttl


__all__ = [
    "DEBATE_MAX_DURATION",
    "DEFAULT_TTL",
    "MAX_RECENT_EXCHANGES",
    "RECENT_EXCHANGES_TTL",
    "STATE_TTL",
    "TOOL_GROUP_CACHE_TTL",
    "VALID_TOOL_GROUPS",
    "BudgetExceededInOrchestratorError",
    "ConversationDomainError",
    "ConversationSession",
    "ConversationSessionRepository",
    "ConversationSessionService",
    "Exchange",
    "InvalidConversationStateError",
    "OrchestratorError",
    "TooManyToolErrorsError",
    "clear_cached_group",
    "get_cached_group",
    "get_or_create_session",
    "is_expired",
    "reset_to_idle",
    "run_orchestrator",
    "set_cached_group",
    "set_state",
]
