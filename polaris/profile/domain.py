from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class IncomeRecord:
    id: int | None
    telegram_user_id: int
    monthly_income: Decimal
    income_source: str
    effective_date: date
    created_at: datetime
