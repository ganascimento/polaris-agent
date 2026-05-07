import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from polaris.infra.db.enums import ExpenseKind, SubscriptionSubcategory, TransactionCategory

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _validate_reference_month(value: str | None) -> str | None:
    if value is None:
        return value
    if not _MONTH_RE.match(value):
        raise ValueError(f"reference_month must match YYYY-MM, got {value!r}")
    return value


def _validate_description(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("description must not be empty")
    return stripped


def _validate_optional_description(value: str | None) -> str | None:
    if value is None:
        return value
    return _validate_description(value)


def _reject_income_category(
    value: TransactionCategory | None,
) -> TransactionCategory | None:
    if value is TransactionCategory.income:
        raise ValueError(
            "category 'income' is not valid for fixed expenses; "
            "use set_monthly_income to register salary/renda"
        )
    return value


class ListExpensesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_month: str | None = None
    paid_only: bool = False
    unpaid_only: bool = False
    category: TransactionCategory | None = None

    _v_ref = field_validator("reference_month")(lambda v: _validate_reference_month(v))
    _v_category = field_validator("category")(lambda v: _reject_income_category(v))

    @model_validator(mode="after")
    def _check_mutex(self) -> "ListExpensesInput":
        if self.paid_only and self.unpaid_only:
            raise ValueError("paid_only and unpaid_only are mutually exclusive")
        return self


class MarkExpensePaidInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_id: str | None = None
    description: str | None = None
    reference_month: str | None = None

    _v_ref = field_validator("reference_month")(lambda v: _validate_reference_month(v))
    _v_desc = field_validator("description")(lambda v: _validate_optional_description(v))

    @model_validator(mode="after")
    def _check_one_identifier(self) -> "MarkExpensePaidInput":
        if (self.entry_id is None) == (self.description is None):
            raise ValueError("provide exactly one of entry_id or description")
        return self


class UpdateExpenseValueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_id: str | None = None
    description: str | None = None
    reference_month: str | None = None
    new_value: Decimal = Field(gt=0, decimal_places=2)

    _v_ref = field_validator("reference_month")(lambda v: _validate_reference_month(v))
    _v_desc = field_validator("description")(lambda v: _validate_optional_description(v))

    @model_validator(mode="after")
    def _check_one_identifier(self) -> "UpdateExpenseValueInput":
        if (self.entry_id is None) == (self.description is None):
            raise ValueError("provide exactly one of entry_id or description")
        return self


class AddExpenseTemplateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    default_value: Decimal = Field(gt=0, decimal_places=2)
    due_day: int = Field(ge=1, le=31)
    category: TransactionCategory
    kind: ExpenseKind = ExpenseKind.recurring
    subscription_subcategory: SubscriptionSubcategory | None = None
    commitment_id: str | None = None

    _v_desc = field_validator("description")(lambda v: _validate_description(v))
    _v_category = field_validator("category")(lambda v: _reject_income_category(v))

    @model_validator(mode="after")
    def _check_long_term_requires_commitment(self) -> "AddExpenseTemplateInput":
        if self.kind is ExpenseKind.long_term and self.commitment_id is None:
            raise ValueError("long_term kind requires commitment_id")
        return self


class UpdateExpenseTemplateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str | None = None
    description: str | None = None
    new_default_value: Decimal | None = Field(default=None, gt=0, decimal_places=2)
    new_due_day: int | None = Field(default=None, ge=1, le=31)
    new_category: TransactionCategory | None = None

    _v_desc = field_validator("description")(lambda v: _validate_optional_description(v))
    _v_new_category = field_validator("new_category")(lambda v: _reject_income_category(v))

    @model_validator(mode="after")
    def _check_identifier_and_field(self) -> "UpdateExpenseTemplateInput":
        if (self.template_id is None) == (self.description is None):
            raise ValueError("provide exactly one of template_id or description")
        if (
            self.new_default_value is None
            and self.new_due_day is None
            and self.new_category is None
        ):
            raise ValueError(
                "at least one of new_default_value, new_due_day, new_category required"
            )
        return self


class DisableExpenseTemplateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str | None = None
    description: str | None = None
    confirm: bool = False

    _v_desc = field_validator("description")(lambda v: _validate_optional_description(v))

    @model_validator(mode="after")
    def _check_one_identifier(self) -> "DisableExpenseTemplateInput":
        if (self.template_id is None) == (self.description is None):
            raise ValueError("provide exactly one of template_id or description")
        return self


class AddOneShotExpenseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    value: Decimal = Field(gt=0, decimal_places=2)
    due_date: date
    category: TransactionCategory

    _v_desc = field_validator("description")(lambda v: _validate_description(v))
    _v_category = field_validator("category")(lambda v: _reject_income_category(v))


class ListExpenseTemplatesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include_inactive: bool = False


class GetExpenseHistoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str | None = None
    description: str | None = None
    months_back: int = Field(default=12, ge=1, le=60)

    _v_desc = field_validator("description")(lambda v: _validate_optional_description(v))

    @model_validator(mode="after")
    def _check_one_identifier(self) -> "GetExpenseHistoryInput":
        if (self.template_id is None) == (self.description is None):
            raise ValueError("provide exactly one of template_id or description")
        return self


class GetTransactionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    category: TransactionCategory | None = None
    min_value: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    max_value: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check_dates_and_values(self) -> "GetTransactionsInput":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be <= date_to")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError("min_value must be <= max_value")
        return self


class GetSpendByCategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_month: str | None = None
    months_back: int | None = Field(default=None, ge=1, le=60)
    date_from: date | None = None
    date_to: date | None = None

    _v_ref = field_validator("reference_month")(lambda v: _validate_reference_month(v))

    @model_validator(mode="after")
    def _check_exactly_one_mode(self) -> "GetSpendByCategoryInput":
        modes = 0
        if self.reference_month is not None:
            modes += 1
        if self.months_back is not None:
            modes += 1
        if self.date_from is not None or self.date_to is not None:
            if self.date_from is None or self.date_to is None:
                raise ValueError("date_from and date_to must both be set together")
            if self.date_from > self.date_to:
                raise ValueError("date_from must be <= date_to")
            modes += 1
        if modes > 1:
            raise ValueError(
                "exactly one mode allowed: reference_month, months_back, or (date_from, date_to)"
            )
        return self


class DeleteOneShotExpenseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_id: str | None = None
    description: str | None = None
    reference_month: str | None = None

    _v_ref = field_validator("reference_month")(lambda v: _validate_reference_month(v))
    _v_desc = field_validator("description")(lambda v: _validate_optional_description(v))

    @model_validator(mode="after")
    def _check_one_identifier(self) -> "DeleteOneShotExpenseInput":
        if (self.entry_id is None) == (self.description is None):
            raise ValueError("provide exactly one of entry_id or description")
        return self


class FindEntriesByDescriptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    months_back: int = Field(default=12, ge=1, le=60)

    _v_desc = field_validator("description")(lambda v: _validate_description(v))


class CorrectTransactionCategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: Literal["bank_transaction", "credit_card_invoice_line", "fixed_expense_entry"]
    record_id: str
    new_category: TransactionCategory
    propagate_to_template: bool = True

    @field_validator("record_id")
    @classmethod
    def _record_id_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("record_id must not be empty")
        return stripped

    @model_validator(mode="after")
    def _check_income_only_for_bank_transactions(self) -> "CorrectTransactionCategoryInput":
        if (
            self.new_category is TransactionCategory.income
            and self.source_type != "bank_transaction"
        ):
            raise ValueError(
                "category 'income' is only valid for bank transactions; "
                "fixed expenses and credit-card purchases are outflows"
            )
        return self
