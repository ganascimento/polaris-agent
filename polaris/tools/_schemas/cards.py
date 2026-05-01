import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _validate_reference_month(value: str | None) -> str | None:
    if value is None:
        return value
    if not _MONTH_RE.match(value):
        raise ValueError(f"reference_month must match YYYY-MM, got {value!r}")
    return value


class ListCardsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include_inactive: bool = False


class AddCardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nickname: str = Field(min_length=1, max_length=64)
    last_four_digits: str | None = Field(default=None, pattern=r"^\d{4}$")
    brand: Literal["visa", "mastercard", "amex", "elo", "other"]
    closing_day: int | None = Field(default=None, ge=1, le=31)


class DisableCardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str | None = None
    nickname: str | None = None
    confirm: bool = False

    @model_validator(mode="after")
    def _check_one(self) -> "DisableCardInput":
        if (self.card_id is None) == (self.nickname is None):
            raise ValueError("provide exactly one of card_id or nickname")
        return self


class ListInvoicesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str | None = None
    nickname: str | None = None
    reference_month: str | None = None
    status: Literal["draft", "closed"] | None = None

    @field_validator("reference_month")
    @classmethod
    def _v_ref(cls, v: str | None) -> str | None:
        return _validate_reference_month(v)

    @model_validator(mode="after")
    def _check_card_xor(self) -> "ListInvoicesInput":
        if self.card_id is not None and self.nickname is not None:
            raise ValueError("provide either card_id or nickname, not both")
        return self


class ListPurchasesActiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str | None = None
    nickname: str | None = None

    @model_validator(mode="after")
    def _check_card_xor(self) -> "ListPurchasesActiveInput":
        if self.card_id is not None and self.nickname is not None:
            raise ValueError("provide either card_id or nickname, not both")
        return self


class GetPurchaseHistoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purchase_id: str | None = None
    description: str | None = None
    card_id: str | None = None
    nickname: str | None = None

    @model_validator(mode="after")
    def _check_identifier(self) -> "GetPurchaseHistoryInput":
        if self.purchase_id is None and self.description is None:
            raise ValueError("provide purchase_id or description")
        if self.description is not None and self.card_id is None and self.nickname is None:
            raise ValueError("description requires card_id or nickname")
        if self.card_id is not None and self.nickname is not None:
            raise ValueError("provide either card_id or nickname, not both")
        return self


class GetInvoiceTotalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str | None = None
    nickname: str | None = None
    reference_month: str | None = None

    @field_validator("reference_month")
    @classmethod
    def _v_ref(cls, v: str | None) -> str | None:
        return _validate_reference_month(v)

    @model_validator(mode="after")
    def _check_card_xor(self) -> "GetInvoiceTotalInput":
        if self.card_id is not None and self.nickname is not None:
            raise ValueError("provide either card_id or nickname, not both")
        return self
