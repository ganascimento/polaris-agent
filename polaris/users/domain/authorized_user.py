from dataclasses import dataclass
from datetime import datetime


@dataclass
class AuthorizedUser:
    telegram_user_id: int
    created_at: datetime
    id: int | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        if self.telegram_user_id <= 0:
            raise ValueError("telegram_user_id must be positive")
