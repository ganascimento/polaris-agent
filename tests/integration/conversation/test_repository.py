from datetime import UTC, datetime

from sqlalchemy import text

from polaris.conversation.domain.conversation_session import (
    ConversationSession,
    Exchange,
)
from polaris.conversation.repository import ConversationSessionRepository
from polaris.infra.db.enums import ConversationState


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


def test_repository_find_by_user_returns_none(integration_db_session):
    repo = ConversationSessionRepository(integration_db_session)
    assert repo.find_by_user(99) is None


def test_repository_save_persists_state_payload_json(integration_db_session):
    repo = ConversationSessionRepository(integration_db_session)
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.awaiting_confirmation,
        state_payload={"token": "abc", "step": "x"},
        recent_exchanges=[],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    saved = repo.save(entity)
    assert saved.state_payload == {"token": "abc", "step": "x"}

    fetched = repo.find_by_user(42)
    assert fetched is not None
    assert fetched.state == ConversationState.awaiting_confirmation
    assert fetched.state_payload == {"token": "abc", "step": "x"}


def test_repository_save_roundtrip_preserves_recent_exchanges(integration_db_session):
    repo = ConversationSessionRepository(integration_db_session)
    ts = _now()
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.idle,
        state_payload=None,
        recent_exchanges=[
            Exchange(user="oi", bot="hello", ts=ts),
            Exchange(user="how are you", bot="fine", ts=ts),
        ],
        state_updated_at=ts,
        last_message_at=ts,
    )
    repo.save(entity)

    raw = integration_db_session.execute(
        text("SELECT recent_exchanges FROM conversation_session WHERE telegram_user_id = 42")
    ).scalar_one()
    import json

    parsed = json.loads(raw) if isinstance(raw, str) else raw
    assert isinstance(parsed, list)
    assert len(parsed) == 2
    assert parsed[0]["user"] == "oi"
    assert parsed[0]["bot"] == "hello"
    assert "ts" in parsed[0]

    fetched = repo.find_by_user(42)
    assert fetched is not None
    assert len(fetched.recent_exchanges) == 2
    assert fetched.recent_exchanges[0].user == "oi"
    assert fetched.recent_exchanges[0].bot == "hello"
    assert fetched.recent_exchanges[0].ts == ts


def test_repository_delete_by_user(integration_db_session):
    repo = ConversationSessionRepository(integration_db_session)
    entity = ConversationSession(
        telegram_user_id=42,
        state=ConversationState.idle,
        state_payload=None,
        recent_exchanges=[],
        state_updated_at=_now(),
        last_message_at=_now(),
    )
    repo.save(entity)
    assert repo.find_by_user(42) is not None
    repo.delete_by_user(42)
    assert repo.find_by_user(42) is None
