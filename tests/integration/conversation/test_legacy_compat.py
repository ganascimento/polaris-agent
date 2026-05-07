from datetime import UTC, datetime, timedelta

from polaris.conversation import (
    DEFAULT_TTL,
    get_or_create_session,
    is_expired,
    reset_to_idle,
    set_state,
)
from polaris.infra.db.enums import ConversationState
from polaris.infra.db.models.conversation_session import ConversationSessionModel


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


def test_legacy_default_ttl_is_thirty_minutes():
    assert DEFAULT_TTL == timedelta(minutes=30)


def test_legacy_get_or_create_session_returns_model(integration_db_session):
    row = get_or_create_session(integration_db_session, 42)
    assert isinstance(row, ConversationSessionModel)
    assert row.telegram_user_id == 42
    assert row.state == ConversationState.idle
    assert row.state_payload is None


def test_legacy_get_or_create_session_idempotent(integration_db_session):
    a = get_or_create_session(integration_db_session, 42)
    b = get_or_create_session(integration_db_session, 42)
    assert a.telegram_user_id == b.telegram_user_id
    assert a.state == b.state


def test_legacy_set_state_compat(integration_db_session):
    set_state(
        integration_db_session,
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"token": "abc"},
        now=_now(),
    )
    row = integration_db_session.get(ConversationSessionModel, 42)
    assert row is not None
    assert row.state == ConversationState.awaiting_confirmation
    assert row.state_payload == {"token": "abc"}
    assert row.state_updated_at is not None
    assert row.last_message_at is not None


def test_legacy_reset_to_idle_compat(integration_db_session):
    set_state(
        integration_db_session,
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=_now(),
    )
    reset_to_idle(integration_db_session, 42, now=_now() + timedelta(minutes=1))
    row = integration_db_session.get(ConversationSessionModel, 42)
    assert row is not None
    assert row.state == ConversationState.idle
    assert row.state_payload is None


def test_legacy_is_expired_false_when_idle(integration_db_session):
    row = get_or_create_session(integration_db_session, 42)
    far_future = _now() + timedelta(days=365)
    assert is_expired(row, now=far_future) is False


def test_legacy_is_expired_true_when_past_ttl(integration_db_session):
    set_state(
        integration_db_session,
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=_now(),
    )
    row = integration_db_session.get(ConversationSessionModel, 42)
    far = _now() + DEFAULT_TTL + timedelta(seconds=1)
    assert is_expired(row, now=far) is True


def test_legacy_is_expired_false_when_within_ttl(integration_db_session):
    set_state(
        integration_db_session,
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"x": 1},
        now=_now(),
    )
    row = integration_db_session.get(ConversationSessionModel, 42)
    near = _now() + DEFAULT_TTL - timedelta(seconds=1)
    assert is_expired(row, now=near) is False
