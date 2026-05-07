from datetime import UTC, datetime, timedelta

import pytest

from polaris.conversation.domain.conversation_session import (
    MAX_RECENT_EXCHANGES,
    RECENT_EXCHANGES_TTL,
    STATE_TTL,
)
from polaris.conversation.domain.exceptions import InvalidConversationStateError
from polaris.conversation.service import ConversationSessionService
from polaris.infra.db.enums import ConversationState


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


def test_service_get_or_create_idempotent(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    a = svc.get_or_create(42, now=_now())
    b = svc.get_or_create(42, now=_now() + timedelta(seconds=10))
    assert a.telegram_user_id == 42
    assert b.telegram_user_id == 42
    assert a.state == ConversationState.idle
    assert b.state == ConversationState.idle
    # state_updated_at preserved from initial creation
    assert b.state_updated_at == a.state_updated_at


def test_service_set_state_persists(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.get_or_create(42, now=_now())
    later = _now() + timedelta(minutes=1)
    saved = svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"token": "abc"},
        now=later,
    )
    assert saved.state == ConversationState.awaiting_confirmation
    assert saved.state_payload == {"token": "abc"}
    assert saved.state_updated_at == later
    assert saved.last_message_at == later


def test_service_set_state_rejects_non_idle_without_payload(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    with pytest.raises(InvalidConversationStateError):
        svc.set_state(
            42,
            state=ConversationState.awaiting_confirmation,
            payload=None,
            now=_now(),
        )


def test_service_reset_to_idle(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=_now(),
    )
    later = _now() + timedelta(minutes=1)
    saved = svc.reset_to_idle(42, now=later)
    assert saved.state == ConversationState.idle
    assert saved.state_payload is None


def test_service_append_exchange_trims_to_max(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    base = _now()
    svc.get_or_create(42, now=base)
    for i in range(MAX_RECENT_EXCHANGES + 2):
        svc.append_exchange(
            42,
            user=f"u{i}",
            bot=f"b{i}",
            now=base + timedelta(seconds=i),
        )
    fetched = svc._repo.find_by_user(42)
    assert fetched is not None
    assert len(fetched.recent_exchanges) == MAX_RECENT_EXCHANGES
    assert fetched.recent_exchanges[0].user == "u2"


def test_service_append_exchange_does_not_touch_state_updated_at(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    initial = _now()
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=initial,
    )
    later = initial + timedelta(minutes=5)
    svc.append_exchange(42, user="u", bot="b", now=later)
    fetched = svc._repo.find_by_user(42)
    assert fetched is not None
    assert fetched.state_updated_at == initial
    assert fetched.last_message_at == later


def test_service_find_active_state_filters_idle(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.get_or_create(42, now=_now())
    assert svc.find_active_state(42, now=_now()) is None


def test_service_find_active_state_filters_expired(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=_now(),
    )
    far = _now() + STATE_TTL + timedelta(seconds=1)
    assert svc.find_active_state(42, now=far) is None


def test_service_find_active_state_returns_entity(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=_now(),
    )
    near = _now() + STATE_TTL - timedelta(seconds=1)
    entity = svc.find_active_state(42, now=near)
    assert entity is not None
    assert entity.state == ConversationState.awaiting_confirmation


def test_service_find_active_recent_exchanges_filters_expired(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.append_exchange(42, user="u", bot="b", now=_now())
    far = _now() + RECENT_EXCHANGES_TTL + timedelta(seconds=1)
    assert svc.find_active_recent_exchanges(42, now=far) == []


def test_service_find_active_recent_exchanges_returns_within_ttl(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.append_exchange(42, user="u", bot="b", now=_now())
    near = _now() + RECENT_EXCHANGES_TTL - timedelta(seconds=1)
    exchanges = svc.find_active_recent_exchanges(42, now=near)
    assert len(exchanges) == 1
    assert exchanges[0].user == "u"
    assert exchanges[0].bot == "b"
