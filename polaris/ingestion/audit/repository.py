from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.ingestion.audit.domain import IngestionLog
from polaris.ingestion.audit.mapper import IngestionLogMapper


class IngestionLogRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def insert(self, log: IngestionLog) -> IngestionLog:
        row = IngestionLogMapper.to_model(log)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)
        return IngestionLogMapper.to_entity(row)

    def find_by_id(self, log_id: str) -> IngestionLog | None:
        row = self._session.get(IngestionLogModel, log_id)
        return IngestionLogMapper.to_entity(row) if row else None

    def list_recent(self, *, limit: int = 10) -> list[IngestionLog]:
        rows = self._session.scalars(
            select(IngestionLogModel)
            .order_by(IngestionLogModel.uploaded_at.desc())
            .limit(limit)
        ).all()
        return [IngestionLogMapper.to_entity(r) for r in rows]
