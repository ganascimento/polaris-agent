from __future__ import annotations

from datetime import UTC, datetime

from loguru import logger

from polaris.conversation.domain.conversation_session import STATE_TTL
from polaris.conversation.service import ConversationSessionService

VALID_TOOL_GROUPS: frozenset[str] = frozenset(
    {"expenses", "cards", "forecasts", "alerts", "analysis", "system"}
)
TOOL_GROUP_CACHE_TTL = STATE_TTL


def set_cached_group(
    service: ConversationSessionService,
    telegram_user_id: int,
    group: str,
    *,
    now: datetime,
) -> None:
    if group not in VALID_TOOL_GROUPS:
        raise ValueError(
            f"invalid tool group {group!r}; expected one of {sorted(VALID_TOOL_GROUPS)}"
        )
    entity = service.get_or_create(telegram_user_id, now=now)
    existing = entity.state_payload or {}
    entity.state_payload = {
        **existing,
        "tool_group": group,
        "classified_at": now.isoformat(),
    }
    service._repo.save(entity)


def get_cached_group(
    service: ConversationSessionService,
    telegram_user_id: int,
    *,
    now: datetime,
) -> str | None:
    entity = service._repo.find_by_user(telegram_user_id)
    if entity is None:
        return None
    if entity.is_state_expired(now=now):
        return None
    payload = entity.state_payload
    if not payload:
        return None
    value = payload.get("tool_group")
    if value is None:
        return None
    if not isinstance(value, str):
        logger.warning(
            "tool_group cache value is not a string (uid={}, type={})",
            telegram_user_id,
            type(value).__name__,
        )
        return None
    if value not in VALID_TOOL_GROUPS:
        logger.warning(
            "tool_group cache value is invalid (uid={}, value={})",
            telegram_user_id,
            value,
        )
        return None
    if _cache_expired(payload.get("classified_at"), entity.state_updated_at, now=now):
        return None
    return value


def clear_cached_group(
    service: ConversationSessionService,
    telegram_user_id: int,
    *,
    now: datetime,
) -> None:
    entity = service._repo.find_by_user(telegram_user_id)
    if entity is None:
        return
    payload = entity.state_payload
    if not payload:
        return
    new_payload = {k: v for k, v in payload.items() if k not in {"tool_group", "classified_at"}}
    entity.state_payload = new_payload
    service._repo.save(entity)


def _cache_expired(classified_at: object, fallback: datetime | None, *, now: datetime) -> bool:
    if isinstance(classified_at, str):
        try:
            start = datetime.fromisoformat(classified_at.replace("Z", "+00:00"))
        except ValueError:
            logger.warning("tool_group cache classified_at is invalid: {}", classified_at)
            return True
    elif fallback is not None:
        start = fallback
    else:
        return True
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    effective_now = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return (effective_now - start) > TOOL_GROUP_CACHE_TTL
