from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from polaris.conversation.domain.conversation_session import (
    MAX_RECENT_EXCHANGES,
    RECENT_EXCHANGES_TTL,
    STATE_TTL,
    ConversationSession,
    Exchange,
)
from polaris.conversation.domain.exceptions import InvalidConversationStateError
from polaris.infra.db.enums import ConversationState


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


def _idle_session(uid: int = 42) -> ConversationSession:
    now = _now()
    return ConversationSession(
        telegram_user_id=uid,
        state=ConversationState.idle,
        state_payload=None,
        recent_exchanges=[],
        state_updated_at=now,
        last_message_at=now,
    )


def test_exchange_is_frozen():
    ex = Exchange(user="hi", bot="hello", ts=_now())
    with pytest.raises(FrozenInstanceError):
        ex.user = "modified"  # type: ignore[misc]


def test_session_transition_to_state():
    session = _idle_session()
    target = _now() + timedelta(seconds=1)
    session.transition_to(
        ConversationState.awaiting_confirmation,
        {"token": "abc"},
        now=target,
    )
    assert session.state == ConversationState.awaiting_confirmation
    assert session.state_payload == {"token": "abc"}
    assert session.state_updated_at == target
    assert session.last_message_at == target


def test_session_transition_to_idle_clears_payload():
    session = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.awaiting_confirmation,
        state_payload={"token": "abc"},
        recent_exchanges=[],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    later = _now() + timedelta(minutes=1)
    session.transition_to(ConversationState.idle, None, now=later)
    assert session.state == ConversationState.idle
    assert session.state_payload is None
    assert session.state_updated_at == later
    assert session.last_message_at == later


def test_session_transition_to_non_idle_requires_payload():
    session = _idle_session()
    with pytest.raises(InvalidConversationStateError):
        session.transition_to(
            ConversationState.awaiting_confirmation,
            None,
            now=_now(),
        )


def test_session_post_init_validates_invariant():
    with pytest.raises(InvalidConversationStateError):
        ConversationSession(
            telegram_user_id=42,
            state=ConversationState.awaiting_confirmation,
            state_payload=None,
            recent_exchanges=[],
            state_updated_at=_now(),
            last_message_at=_now(),
        )


def test_session_reset_to_idle_is_idempotent():
    session = _idle_session()
    later = _now() + timedelta(seconds=1)
    session.reset_to_idle(now=later)
    session.reset_to_idle(now=later)
    assert session.state == ConversationState.idle
    assert session.state_payload is None


def test_session_append_exchange_appends_and_trims():
    session = _idle_session()
    base = _now()
    for i in range(MAX_RECENT_EXCHANGES + 2):
        session.append_exchange(
            user=f"u{i}",
            bot=f"b{i}",
            now=base + timedelta(seconds=i),
        )
    assert len(session.recent_exchanges) == MAX_RECENT_EXCHANGES
    assert session.recent_exchanges[0].user == "u2"
    assert session.recent_exchanges[-1].user == f"u{MAX_RECENT_EXCHANGES + 1}"


def test_session_append_exchange_does_not_touch_state_updated_at():
    session = _idle_session()
    initial_state_updated = session.state_updated_at
    later = _now() + timedelta(minutes=5)
    session.append_exchange(user="u", bot="b", now=later)
    assert session.state_updated_at == initial_state_updated
    assert session.last_message_at == later


def test_is_state_expired_false_when_idle():
    session = _idle_session()
    far_future = _now() + STATE_TTL + timedelta(hours=1)
    assert session.is_state_expired(now=far_future) is False


def test_is_state_expired_true_when_past_ttl():
    session = _idle_session()
    session.transition_to(
        ConversationState.awaiting_confirmation,
        {"x": 1},
        now=_now(),
    )
    far = _now() + STATE_TTL + timedelta(seconds=1)
    assert session.is_state_expired(now=far) is True


def test_is_state_expired_false_when_within_ttl():
    session = _idle_session()
    session.transition_to(
        ConversationState.awaiting_confirmation,
        {"x": 1},
        now=_now(),
    )
    near = _now() + STATE_TTL - timedelta(seconds=1)
    assert session.is_state_expired(now=near) is False


def test_is_recent_exchanges_expired_compares_last_message_at():
    session = _idle_session()
    session.last_message_at = _now()
    near = _now() + RECENT_EXCHANGES_TTL - timedelta(seconds=1)
    far = _now() + RECENT_EXCHANGES_TTL + timedelta(seconds=1)
    assert session.is_recent_exchanges_expired(now=near) is False
    assert session.is_recent_exchanges_expired(now=far) is True
