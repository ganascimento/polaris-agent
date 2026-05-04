from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.orm import Session

from polaris.db.enums import DebateStatus
from polaris.db.models.debate_session import DebateSessionModel
from polaris.debate.domain.debate_session import DebateSession
from polaris.debate.domain.snapshot import Snapshot
from polaris.debate.mapper import DebateSessionMapper


class DebateSessionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._mapper = DebateSessionMapper()

    def create_with_snapshot(
        self,
        *,
        telegram_user_id: int,
        snapshot: Snapshot,
        status: DebateStatus = DebateStatus.running,
    ) -> DebateSession:
        now = datetime.now(UTC)
        debate = DebateSession(
            id=str(uuid4()),
            telegram_user_id=telegram_user_id,
            snapshot=snapshot,
            status=status,
            r1_messages=None,
            r2_messages=None,
            pending_question=None,
            created_at=now,
            updated_at=now,
        )
        model = DebateSessionMapper.to_model(debate)
        self._session.add(model)
        self._session.flush()
        return debate

    def load(self, debate_id: str) -> DebateSession | None:
        model = self._session.get(DebateSessionModel, debate_id)
        if model is None:
            return None
        return DebateSessionMapper.to_entity(model)

    def save(self, debate: DebateSession) -> None:
        debate.updated_at = datetime.now(UTC)
        model = self._session.get(DebateSessionModel, debate.id)
        if model is None:
            raise ValueError(f"debate {debate.id} not found")
        DebateSessionMapper.to_model(debate, row=model)
