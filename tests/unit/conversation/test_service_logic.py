from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from polaris.conversation.domain.conversation_session import (
    RECENT_EXCHANGES_TTL,
    STATE_TTL,
    ConversationSession,
    Exchange,
)
from polaris.conversation.service import ConversationSessionService
from polaris.infra.db.enums import ConversationState


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


def _service_with_mock_repo() -> tuple[ConversationSessionService, MagicMock]:
    service = ConversationSessionService.__new__(ConversationSessionService)
    repo = MagicMock()
    service._repo = repo
    return service, repo


def test_find_active_state_returns_none_when_session_missing():
    service, repo = _service_with_mock_repo()
    repo.find_by_user.return_value = None
    assert service.find_active_state(42, now=_now()) is None


def test_find_active_state_returns_none_when_idle():
    service, repo = _service_with_mock_repo()
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.idle,
        state_payload=None,
        recent_exchanges=[],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    repo.find_by_user.return_value = entity
    assert service.find_active_state(42, now=_now()) is None


def test_find_active_state_returns_none_when_expired():
    service, repo = _service_with_mock_repo()
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.awaiting_confirmation,
        state_payload={"x": 1},
        recent_exchanges=[],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    repo.find_by_user.return_value = entity
    far = _now() + STATE_TTL + timedelta(seconds=1)
    assert service.find_active_state(42, now=far) is None


def test_find_active_state_returns_entity_when_active():
    service, repo = _service_with_mock_repo()
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.awaiting_confirmation,
        state_payload={"x": 1},
        recent_exchanges=[],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    repo.find_by_user.return_value = entity
    near = _now() + STATE_TTL - timedelta(seconds=1)
    assert service.find_active_state(42, now=near) is entity


def test_find_active_recent_exchanges_returns_empty_when_session_missing():
    service, repo = _service_with_mock_repo()
    repo.find_by_user.return_value = None
    assert service.find_active_recent_exchanges(42, now=_now()) == []


def test_find_active_recent_exchanges_filters_expired():
    service, repo = _service_with_mock_repo()
    ex = Exchange(user="u", bot="b", ts=_now())
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.idle,
        state_payload=None,
        recent_exchanges=[ex],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    repo.find_by_user.return_value = entity
    far = _now() + RECENT_EXCHANGES_TTL + timedelta(seconds=1)
    assert service.find_active_recent_exchanges(42, now=far) == []


def test_find_active_recent_exchanges_returns_when_within_ttl():
    service, repo = _service_with_mock_repo()
    ex = Exchange(user="u", bot="b", ts=_now())
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.idle,
        state_payload=None,
        recent_exchanges=[ex],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    repo.find_by_user.return_value = entity
    near = _now() + RECENT_EXCHANGES_TTL - timedelta(seconds=1)
    assert service.find_active_recent_exchanges(42, now=near) == [ex]
