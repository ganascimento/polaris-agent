from dataclasses import dataclass
from datetime import datetime

from polaris.cards.domain.exceptions import (
    CardAlreadyDisabledError,
    CardClosingDayAlreadySetError,
    InvalidCreditCardError,
)
from polaris.infra.db.enums import CreditCardBrand


@dataclass
class CreditCard:
    id: str | None
    nickname: str
    last_four_digits: str | None
    brand: CreditCardBrand
    closing_day: int | None
    active: bool

    def __post_init__(self) -> None:
        if not self.nickname or not self.nickname.strip():
            raise InvalidCreditCardError("nickname is required")
        self.nickname = self.nickname.strip()
        if self.last_four_digits is not None:
            digits = self.last_four_digits.strip()
            if not (digits.isdigit() and len(digits) == 4):
                raise InvalidCreditCardError(
                    f"last_four_digits must be 4 digits, got {self.last_four_digits!r}"
                )
            self.last_four_digits = digits
        if self.closing_day is not None and not 1 <= self.closing_day <= 31:
            raise InvalidCreditCardError(f"closing_day must be in 1..31, got {self.closing_day}")

    def set_closing_day(self, day: int) -> bool:
        if not 1 <= day <= 31:
            raise InvalidCreditCardError(f"closing_day must be in 1..31, got {day}")
        if self.closing_day is None:
            self.closing_day = day
            return True
        if self.closing_day == day:
            return False
        raise CardClosingDayAlreadySetError(self.closing_day, day)

    def disable(self, *, now: datetime) -> None:
        _ = now
        if not self.active:
            raise CardAlreadyDisabledError(f"card {self.nickname!r} is already disabled")
        self.active = False

    def is_active(self) -> bool:
        return self.active
