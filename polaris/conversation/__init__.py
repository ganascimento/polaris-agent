"""Minimal conversation_session helpers used by feature 25.

Placeholder; feature 40 entrega o módulo completo (sliding window, TTL
multi-tipo, recent_exchanges). Aqui apenas o suficiente para que os handlers
de upload mantenham `state` + `state_payload` por `telegram_user_id`.

The TTL constant lives here so `callback_handler` can detect expired
sessions and reset to idle.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from polaris.db.enums import ConversationState
from polaris.db.models.conversation_session import ConversationSessionModel

DEFAULT_TTL = timedelta(minutes=30)


def get_or_create_session(
    session: Session, telegram_user_id: int
) -> ConversationSessionModel:
    row = session.get(ConversationSessionModel, telegram_user_id)
    if row is None:
        row = ConversationSessionModel(
            telegram_user_id=telegram_user_id,
            state=ConversationState.idle,
            state_payload=None,
        )
        session.add(row)
        session.flush()
    return row


def set_state(
    session: Session,
    telegram_user_id: int,
    *,
    state: ConversationState,
    payload: dict[str, Any] | None,
    now: datetime | None = None,
) -> None:
    row = get_or_create_session(session, telegram_user_id)
    row.state = state
    row.state_payload = payload
    effective_now = now or datetime.now(UTC)
    row.state_updated_at = effective_now
    row.last_message_at = effective_now
    session.flush()


def reset_to_idle(
    session: Session, telegram_user_id: int, *, now: datetime | None = None
) -> None:
    set_state(
        session,
        telegram_user_id,
        state=ConversationState.idle,
        payload=None,
        now=now,
    )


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
    "DEFAULT_TTL",
    "get_or_create_session",
    "is_expired",
    "reset_to_idle",
    "set_state",
]
