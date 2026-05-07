from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from polaris.infra.db.models.authorized_user import AuthorizedUserModel
from polaris.infra.db.upsert import upsert_returning_model
from polaris.users.domain.authorized_user import AuthorizedUser
from polaris.users.mapper import AuthorizedUserMapper


class AuthorizedUserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self) -> list[AuthorizedUser]:
        rows = (
            self._session.execute(
                select(AuthorizedUserModel).order_by(AuthorizedUserModel.created_at)
            )
            .scalars()
            .all()
        )
        return [AuthorizedUserMapper.to_entity(row) for row in rows]

    def list_ids(self) -> list[int]:
        rows = self._session.execute(
            select(AuthorizedUserModel.telegram_user_id).order_by(AuthorizedUserModel.created_at)
        ).all()
        return [row[0] for row in rows]

    def find_by_telegram_id(self, telegram_user_id: int) -> AuthorizedUser | None:
        row = self._session.execute(
            select(AuthorizedUserModel).where(
                AuthorizedUserModel.telegram_user_id == telegram_user_id
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return AuthorizedUserMapper.to_entity(row)

    def add(self, telegram_user_id: int, label: str | None = None) -> AuthorizedUser:
        row = upsert_returning_model(
            self._session,
            AuthorizedUserModel,
            conflict_columns=["telegram_user_id"],
            values={"telegram_user_id": telegram_user_id, "label": label},
            update_columns=["label"],
        )
        return AuthorizedUserMapper.to_entity(row)

    def remove(self, telegram_user_id: int) -> bool:
        result = self._session.execute(
            delete(AuthorizedUserModel).where(
                AuthorizedUserModel.telegram_user_id == telegram_user_id
            )
        )
        return (result.rowcount or 0) > 0
