from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EvaluatePurchaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(..., min_length=1)
    total_value: Decimal = Field(..., gt=0)
    installments: int = Field(default=1, ge=1, le=120)
    installment_value: Decimal | None = Field(default=None)
    intended_date: date | None = Field(default=None)
    user_intent: str | None = Field(default=None, max_length=500)
    monthly_income: Decimal | None = Field(default=None, gt=0)

    @field_validator("description")
    @classmethod
    def _strip_description(cls, value: str) -> str:
        v = value.strip()
        if not v:
            raise ValueError("description must not be empty")
        return v

    @field_validator("total_value", "installment_value", "monthly_income", mode="before")
    @classmethod
    def _coerce_decimal(cls, v: Any) -> Any:
        if v is None or isinstance(v, Decimal):
            return v
        if isinstance(v, (int, float)):
            return Decimal(str(v))
        if isinstance(v, str):
            try:
                return Decimal(v)
            except InvalidOperation as exc:
                raise ValueError("must be a number") from exc
        return v


class GetRecentDecisionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=10, ge=1, le=50)
    recommendation: (
        Literal["proceed", "reject", "proceed_with_conditions", "no_recommendation"] | None
    ) = None


class SetMonthlyIncomeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monthly_income: Decimal = Field(..., gt=0)
    effective_date: date | None = Field(default=None)
    income_source: str = Field(default="user_declared", min_length=1, max_length=80)

    @field_validator("monthly_income", mode="before")
    @classmethod
    def _coerce_income(cls, v: Any) -> Any:
        return EvaluatePurchaseInput._coerce_decimal(v)

    @field_validator("income_source")
    @classmethod
    def _strip_source(cls, value: str) -> str:
        v = value.strip()
        if not v:
            raise ValueError("income_source must not be empty")
        return v


class GetFinancialProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListIncomeHistoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=10, ge=1, le=50)


class DeleteIncomeRecordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_date: date
    monthly_income: Decimal | None = Field(default=None, gt=0)

    @field_validator("monthly_income", mode="before")
    @classmethod
    def _coerce_value(cls, v: Any) -> Any:
        return EvaluatePurchaseInput._coerce_decimal(v)
