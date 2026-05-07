from datetime import UTC, datetime, timedelta

from polaris.conversation.domain.conversation_session import STATE_TTL
from polaris.conversation.service import ConversationSessionService
from polaris.conversation.tool_group_cache import (
    clear_cached_group,
    get_cached_group,
    set_cached_group,
)
from polaris.infra.db.enums import ConversationState


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


def test_set_get_roundtrip(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    set_cached_group(svc, 42, "expenses", now=_now())
    assert get_cached_group(svc, 42, now=_now()) == "expenses"


def test_set_overwrites_previous_group(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    set_cached_group(svc, 42, "expenses", now=_now())
    later = _now() + timedelta(seconds=10)
    set_cached_group(svc, 42, "cards", now=later)
    assert get_cached_group(svc, 42, now=later) == "cards"
    entity = svc._repo.find_by_user(42)
    assert entity.state_payload == {
        "tool_group": "cards",
        "classified_at": later.isoformat(),
    }


def test_set_merges_with_existing_flow_payload(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"flow": "x", "data": {}},
        now=_now(),
    )
    later = _now() + timedelta(seconds=5)
    set_cached_group(svc, 42, "cards", now=later)
    entity = svc._repo.find_by_user(42)
    assert entity.state_payload == {
        "flow": "x",
        "data": {},
        "tool_group": "cards",
        "classified_at": later.isoformat(),
    }


def test_clear_after_set(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"flow": "x", "data": {"id": 1}},
        now=_now(),
    )
    later = _now() + timedelta(seconds=5)
    set_cached_group(svc, 42, "cards", now=later)
    clear_cached_group(svc, 42, now=later)
    entity = svc._repo.find_by_user(42)
    assert entity.state_payload == {"flow": "x", "data": {"id": 1}}


def test_get_returns_none_when_state_expired(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    initial = _now()
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"flow": "x", "data": {}},
        now=initial,
    )
    set_cached_group(svc, 42, "cards", now=initial)
    far = initial + STATE_TTL + timedelta(minutes=1)
    assert get_cached_group(svc, 42, now=far) is None


def test_reset_to_idle_clears_cached_group(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    set_cached_group(svc, 42, "expenses", now=_now())
    later = _now() + timedelta(seconds=5)
    svc.reset_to_idle(42, now=later)
    assert get_cached_group(svc, 42, now=later) is None


def test_set_state_to_awaiting_replaces_cached_group(integration_db_session):
    svc = ConversationSessionService(integration_db_session)
    set_cached_group(svc, 42, "expenses", now=_now())
    later = _now() + timedelta(seconds=5)
    svc.set_state(
        42,
        state=ConversationState.awaiting_confirmation,
        payload={"flow": "x"},
        now=later,
    )
    assert get_cached_group(svc, 42, now=later) is None
    entity = svc._repo.find_by_user(42)
    assert entity.state_payload == {"flow": "x"}
