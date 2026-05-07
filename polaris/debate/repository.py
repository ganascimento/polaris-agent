from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from polaris.debate.domain.debate_session import DebateSession
from polaris.debate.domain.snapshot import Snapshot
from polaris.debate.mapper import DebateSessionMapper
from polaris.infra.db.enums import DebateStatus
from polaris.infra.db.models.debate_session import DebateSessionModel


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
            r3_messages=None,
            verdict_data=None,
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

    def list_recent_for_user(
        self,
        *,
        telegram_user_id: int,
        limit: int = 10,
        statuses: tuple[DebateStatus, ...] = (
            DebateStatus.completed,
            DebateStatus.paused_awaiting_user,
        ),
    ) -> list[DebateSession]:
        from sqlalchemy import select

        stmt = (
            select(DebateSessionModel)
            .where(
                DebateSessionModel.telegram_user_id == telegram_user_id,
                DebateSessionModel.status.in_(statuses),
            )
            .order_by(DebateSessionModel.updated_at.desc())
            .limit(limit)
        )
        rows = self._session.scalars(stmt).all()
        return [DebateSessionMapper.to_entity(row) for row in rows]

    def abandon_other_paused_for_user(self, *, telegram_user_id: int, except_debate_id: str) -> int:
        stmt = (
            update(DebateSessionModel)
            .where(
                DebateSessionModel.telegram_user_id == telegram_user_id,
                DebateSessionModel.status == DebateStatus.paused_awaiting_user,
                DebateSessionModel.id != except_debate_id,
            )
            .values(
                status=DebateStatus.abandoned,
                updated_at=datetime.now(UTC),
            )
        )
        result = self._session.execute(stmt)
        self._session.flush()
        return result.rowcount or 0
