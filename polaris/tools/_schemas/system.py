import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_YYYYMM = re.compile(r"^\d{4}-\d{2}$")


class GetLocaleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetLocaleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locale: Literal["pt-BR", "en-US"]


class GetLlmConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetLlmStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_month: str | None = Field(default=None)

    @field_validator("reference_month")
    @classmethod
    def _validate_month(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not _YYYYMM.match(v):
            raise ValueError("reference_month must be YYYY-MM")
        month = int(v.split("-")[1])
        if month < 1 or month > 12:
            raise ValueError("reference_month month must be between 01 and 12")
        return v


class GetSystemStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
