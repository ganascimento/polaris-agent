from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from polaris.conversation.domain.conversation_session import (
    STATE_TTL,
    ConversationSession,
)
from polaris.conversation.tool_group_cache import (
    TOOL_GROUP_CACHE_TTL,
    VALID_TOOL_GROUPS,
    clear_cached_group,
    get_cached_group,
    set_cached_group,
)
from polaris.infra.db.enums import ConversationState


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


@dataclass
class _StubRepo:
    entity: ConversationSession | None = None
    save_calls: list[ConversationSession] = field(default_factory=list)

    def find_by_user(self, telegram_user_id: int) -> ConversationSession | None:
        return self.entity

    def save(self, entity: ConversationSession) -> ConversationSession:
        self.entity = entity
        self.save_calls.append(entity)
        return entity


@dataclass
class _StubService:
    _repo: _StubRepo = field(default_factory=_StubRepo)

    def get_or_create(self, telegram_user_id: int, *, now: datetime) -> ConversationSession:
        if self._repo.entity is not None:
            return self._repo.entity
        created = ConversationSession(
            telegram_user_id=telegram_user_id,
            state=ConversationState.idle,
            state_payload=None,
            recent_exchanges=[],
            state_updated_at=now,
            last_message_at=now,
        )
        self._repo.entity = created
        return created


def _make_service(entity: ConversationSession | None = None) -> _StubService:
    svc = _StubService()
    svc._repo.entity = entity
    return svc


def _entity(
    *,
    state: ConversationState = ConversationState.idle,
    payload: dict[str, Any] | None = None,
    state_updated_at: datetime | None = None,
) -> ConversationSession:
    return ConversationSession(
        telegram_user_id=42,
        state=state,
        state_payload=payload,
        recent_exchanges=[],
        state_updated_at=state_updated_at or _now(),
        last_message_at=_now(),
    )


def test_constants():
    assert VALID_TOOL_GROUPS == frozenset(
        {"expenses", "cards", "forecasts", "alerts", "analysis", "system"}
    )
    assert TOOL_GROUP_CACHE_TTL == STATE_TTL


def test_set_cached_group_rejects_invalid():
    svc = _make_service()
    with pytest.raises(ValueError, match="bogus"):
        set_cached_group(svc, 42, "bogus", now=_now())


def test_set_cached_group_persists_payload():
    svc = _make_service()
    set_cached_group(svc, 42, "expenses", now=_now())
    assert svc._repo.entity is not None
    assert svc._repo.entity.state_payload == {
        "tool_group": "expenses",
        "classified_at": _now().isoformat(),
    }


def test_set_cached_group_does_not_touch_state_updated_at():
    initial = _now()
    entity = _entity(state_updated_at=initial)
    svc = _make_service(entity)
    later = initial + timedelta(minutes=5)
    set_cached_group(svc, 42, "cards", now=later)
    assert svc._repo.entity is not None
    assert svc._repo.entity.state_updated_at == initial
    assert svc._repo.entity.state == ConversationState.idle


def test_set_cached_group_merges_existing_payload():
    entity = _entity(
        state=ConversationState.awaiting_confirmation,
        payload={"flow": "x", "data": {"id": 1}},
    )
    svc = _make_service(entity)
    set_cached_group(svc, 42, "cards", now=_now())
    assert svc._repo.entity.state_payload == {
        "flow": "x",
        "data": {"id": 1},
        "tool_group": "cards",
        "classified_at": _now().isoformat(),
    }


def test_get_cached_group_returns_none_when_session_missing():
    svc = _make_service()
    assert get_cached_group(svc, 42, now=_now()) is None


def test_get_cached_group_returns_none_when_payload_null():
    svc = _make_service(_entity(payload=None))
    assert get_cached_group(svc, 42, now=_now()) is None


def test_get_cached_group_returns_none_when_no_tool_group_key():
    svc = _make_service(
        _entity(state=ConversationState.awaiting_confirmation, payload={"flow": "x"})
    )
    assert get_cached_group(svc, 42, now=_now()) is None


def test_get_cached_group_returns_none_when_value_not_string():
    svc = _make_service(_entity(payload={"tool_group": 123}))
    assert get_cached_group(svc, 42, now=_now()) is None


def test_get_cached_group_returns_none_when_value_invalid():
    svc = _make_service(_entity(payload={"tool_group": "bogus"}))
    assert get_cached_group(svc, 42, now=_now()) is None


def test_get_cached_group_returns_none_when_expired():
    initial = _now()
    entity = _entity(
        state=ConversationState.awaiting_confirmation,
        payload={"tool_group": "expenses", "flow": "x"},
        state_updated_at=initial,
    )
    svc = _make_service(entity)
    far = initial + STATE_TTL + timedelta(seconds=1)
    assert get_cached_group(svc, 42, now=far) is None


def test_get_cached_group_returns_none_when_idle_cache_expired():
    initial = _now()
    entity = _entity(
        payload={
            "tool_group": "expenses",
            "classified_at": initial.isoformat(),
        },
        state_updated_at=initial,
    )
    svc = _make_service(entity)
    far = initial + TOOL_GROUP_CACHE_TTL + timedelta(seconds=1)
    assert get_cached_group(svc, 42, now=far) is None


def test_get_cached_group_returns_value_when_valid():
    svc = _make_service(_entity(payload={"tool_group": "expenses"}))
    assert get_cached_group(svc, 42, now=_now()) == "expenses"


def test_clear_cached_group_preserves_other_keys():
    entity = _entity(
        state=ConversationState.awaiting_confirmation,
        payload={
            "flow": "x",
            "data": {"id": 1},
            "tool_group": "cards",
            "classified_at": _now().isoformat(),
        },
    )
    svc = _make_service(entity)
    clear_cached_group(svc, 42, now=_now())
    assert svc._repo.entity.state_payload == {"flow": "x", "data": {"id": 1}}


def test_clear_cached_group_noop_when_session_missing():
    svc = _make_service()
    clear_cached_group(svc, 42, now=_now())
    assert svc._repo.entity is None
    assert svc._repo.save_calls == []
