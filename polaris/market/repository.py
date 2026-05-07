from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.infra.db.models.market_rate import MarketRateModel
from polaris.infra.db.upsert import upsert, upsert_returning_model
from polaris.market.domain.market_rate import MarketRate
from polaris.market.mapper import MarketRateMapper


class MarketRateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self) -> list[MarketRate]:
        rows = self._session.scalars(select(MarketRateModel).order_by(MarketRateModel.key)).all()
        return [MarketRateMapper.to_entity(r) for r in rows]

    def get(self, key: str) -> MarketRate | None:
        row = self._session.get(MarketRateModel, key)
        return MarketRateMapper.to_entity(row) if row else None

    def upsert(self, key: str, value: Decimal, *, unit: str, now: datetime) -> MarketRate:
        row = upsert_returning_model(
            self._session,
            MarketRateModel,
            conflict_columns=("key",),
            values={"key": key, "value": value, "unit": unit, "updated_at": now},
            update_columns=("value", "unit", "updated_at"),
        )
        return MarketRateMapper.to_entity(row)

    def insert_if_absent(self, key: str, value: Decimal, *, unit: str, now: datetime) -> None:
        upsert(
            self._session,
            MarketRateModel,
            conflict_columns=("key",),
            values={"key": key, "value": value, "unit": unit, "updated_at": now},
            update_columns=[],
        )
