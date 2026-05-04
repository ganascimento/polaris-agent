from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from polaris.market.domain.exceptions import InvalidMarketRateValueError


@dataclass
class MarketRate:
    key: str
    value: Decimal
    unit: str
    updated_at: datetime

    def update(self, *, value: Decimal, now: datetime) -> None:
        if value <= 0:
            raise InvalidMarketRateValueError(f"value must be positive, got {value}")
        self.value = value
        self.updated_at = now
