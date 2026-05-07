from datetime import UTC, datetime
from typing import Any

from polaris.conversation.domain.conversation_session import (
    ConversationSession,
    Exchange,
)
from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.conversation_session import ConversationSessionModel

_JSON_COLUMNS = frozenset({"state_payload", "recent_exchanges"})


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class ConversationSessionMapper(Mapper[ConversationSessionModel, ConversationSession]):
    model = ConversationSessionModel
    entity = ConversationSession

    @classmethod
    def _check_column_types(cls, sa_meta: Any, entity_hints: dict[str, Any]) -> None:
        filtered = {k: v for k, v in entity_hints.items() if k not in _JSON_COLUMNS}
        super()._check_column_types(sa_meta, filtered)

    @classmethod
    def to_entity(cls, row: ConversationSessionModel) -> ConversationSession:
        exchanges_raw = row.recent_exchanges or []
        exchanges: list[Exchange] = []
        for item in exchanges_raw:
            ts_raw = item["ts"]
            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            exchanges.append(Exchange(user=item["user"], bot=item["bot"], ts=ts))
        return ConversationSession(
            telegram_user_id=row.telegram_user_id,
            state=row.state,
            state_payload=row.state_payload,
            recent_exchanges=exchanges,
            state_updated_at=_ensure_utc(row.state_updated_at),
            last_message_at=_ensure_utc(row.last_message_at),
        )

    @classmethod
    def to_model(
        cls,
        entity: ConversationSession,
        row: ConversationSessionModel | None = None,
    ) -> ConversationSessionModel:
        target = (
            row
            if row is not None
            else ConversationSessionModel(
                telegram_user_id=entity.telegram_user_id,
            )
        )
        target.telegram_user_id = entity.telegram_user_id
        target.state = entity.state
        target.state_payload = entity.state_payload
        target.recent_exchanges = [
            {"user": ex.user, "bot": ex.bot, "ts": ex.ts.isoformat()}
            for ex in entity.recent_exchanges
        ]
        if entity.state_updated_at is not None:
            target.state_updated_at = entity.state_updated_at
        if entity.last_message_at is not None:
            target.last_message_at = entity.last_message_at
        return target
