from sqlalchemy.orm import Session

from polaris.users.domain.authorized_user import AuthorizedUser
from polaris.users.repository import AuthorizedUserRepository


class AuthorizedUserService:
    def __init__(self, session: Session) -> None:
        self._repo = AuthorizedUserRepository(session)

    def list_all(self) -> list[AuthorizedUser]:
        return self._repo.list_all()

    def list_ids(self) -> list[int]:
        return self._repo.list_ids()

    def find_by_telegram_id(self, telegram_user_id: int) -> AuthorizedUser | None:
        return self._repo.find_by_telegram_id(telegram_user_id)

    def add(self, telegram_user_id: int, label: str | None = None) -> AuthorizedUser:
        return self._repo.add(telegram_user_id, label)

    def remove(self, telegram_user_id: int) -> bool:
        return self._repo.remove(telegram_user_id)
