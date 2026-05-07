from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from polaris.infra.db.models.user_income_history import UserIncomeHistoryModel
from polaris.profile.domain import IncomeRecord


class UserIncomeHistoryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def latest(self, telegram_user_id: int) -> IncomeRecord | None:
        row = self._session.scalar(
            select(UserIncomeHistoryModel)
            .where(UserIncomeHistoryModel.telegram_user_id == telegram_user_id)
            .order_by(
                UserIncomeHistoryModel.effective_date.desc(),
                UserIncomeHistoryModel.created_at.desc(),
                UserIncomeHistoryModel.id.desc(),
            )
            .limit(1)
        )
        return _to_entity(row) if row else None

    def add(
        self,
        *,
        telegram_user_id: int,
        monthly_income: Decimal,
        effective_date: date,
        income_source: str = "user_declared",
        now: datetime | None = None,
    ) -> IncomeRecord:
        row = UserIncomeHistoryModel(
            telegram_user_id=telegram_user_id,
            monthly_income=monthly_income,
            income_source=income_source,
            effective_date=effective_date,
            created_at=now or datetime.now(UTC),
        )
        self._session.add(row)
        self._session.flush()
        return _to_entity(row)

    def list(self, telegram_user_id: int, *, limit: int = 10) -> list[IncomeRecord]:
        rows = self._session.scalars(
            select(UserIncomeHistoryModel)
            .where(UserIncomeHistoryModel.telegram_user_id == telegram_user_id)
            .order_by(
                UserIncomeHistoryModel.effective_date.desc(),
                UserIncomeHistoryModel.created_at.desc(),
                UserIncomeHistoryModel.id.desc(),
            )
            .limit(limit)
        ).all()
        return [_to_entity(r) for r in rows]

    def delete(
        self,
        *,
        telegram_user_id: int,
        effective_date: date,
        monthly_income: Decimal | None = None,
    ) -> int:
        stmt = delete(UserIncomeHistoryModel).where(
            UserIncomeHistoryModel.telegram_user_id == telegram_user_id,
            UserIncomeHistoryModel.effective_date == effective_date,
        )
        if monthly_income is not None:
            stmt = stmt.where(UserIncomeHistoryModel.monthly_income == monthly_income)
        result = self._session.execute(stmt)
        return int(result.rowcount or 0)


def _to_entity(row: UserIncomeHistoryModel) -> IncomeRecord:
    return IncomeRecord(
        id=row.id,
        telegram_user_id=row.telegram_user_id,
        monthly_income=Decimal(row.monthly_income),
        income_source=row.income_source,
        effective_date=row.effective_date,
        created_at=row.created_at,
    )
