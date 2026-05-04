from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class GetMarketRatesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpdateMarketRateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., min_length=1)
    value: Decimal = Field(..., gt=0)

    @field_validator("value", mode="before")
    @classmethod
    def _coerce_decimal(cls, v: Any) -> Any:
        if isinstance(v, str):
            try:
                return Decimal(v)
            except InvalidOperation as exc:
                raise ValueError("value must be a number") from exc
        return v
