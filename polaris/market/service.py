from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from polaris.market.domain.catalog import DEFAULT_VALUES, KNOWN_KEYS, unit_for
from polaris.market.domain.exceptions import (
    InvalidMarketRateValueError,
    UnknownMarketRateError,
)
from polaris.market.domain.market_rate import MarketRate
from polaris.market.repository import MarketRateRepository


class MarketRateService:
    def __init__(self, session: Session) -> None:
        self._repo = MarketRateRepository(session)

    def list_all(self) -> list[MarketRate]:
        return self._repo.list_all()

    def update_rate(self, key: str, value: Decimal) -> MarketRate:
        if key not in KNOWN_KEYS:
            raise UnknownMarketRateError(key)
        if value <= 0:
            raise InvalidMarketRateValueError("value must be positive")
        existing = self._repo.get(key)
        unit = existing.unit if existing else unit_for(key)
        return self._repo.upsert(key, value, unit=unit, now=datetime.now(UTC))

    def bootstrap_defaults(self, *, now: datetime) -> None:
        for key in sorted(KNOWN_KEYS):
            self._repo.insert_if_absent(key, DEFAULT_VALUES[key], unit=unit_for(key), now=now)
