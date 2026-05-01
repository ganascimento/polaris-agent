import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _validate_reference_month(value: str | None) -> str | None:
    if value is None:
        return value
    if not _MONTH_RE.match(value):
        raise ValueError(f"reference_month must match YYYY-MM, got {value!r}")
    return value


class ForecastMonthCloseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_date: date | None = None


class ForecastCardFreedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    horizon_months: int = Field(default=6, ge=1, le=24)


class GetActiveCommitmentsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CompareMonthsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_months: list[str] = Field(min_length=2, max_length=12)

    @field_validator("reference_months")
    @classmethod
    def _v_each_month(cls, v: list[str]) -> list[str]:
        for item in v:
            if not _MONTH_RE.match(item):
                raise ValueError(f"each reference_month must match YYYY-MM, got {item!r}")
        return v


class GetPatternInsightsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_month: str | None = None

    @field_validator("reference_month")
    @classmethod
    def _v_ref(cls, v: str | None) -> str | None:
        return _validate_reference_month(v)
