from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AlertCategory = Literal["cashflow", "spending", "subscription", "recurring", "summary"]


class MinBalanceThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_balance: Decimal


class PctAboveAvg3mThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pct_above_avg_3m: int = Field(ge=0)


class PctOfAvg3mThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pct_of_avg_3m: int = Field(ge=0)


class WeeksThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weeks: int = Field(ge=1, le=52)


class MaxPerSubcategoryThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_per_subcategory: int = Field(ge=1)


class MonthsThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    months: int = Field(ge=1)


class MonthsAheadThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    months_ahead: int = Field(ge=1)


@dataclass(frozen=True)
class AlertCatalogEntry:
    alert_id: str
    default_enabled: bool
    default_thresholds: dict[str, Any] | None
    description: str
    category: AlertCategory = "cashflow"
    thresholds_schema: type[BaseModel] | None = field(default=None)


ALERT_CATALOG: tuple[AlertCatalogEntry, ...] = (
    AlertCatalogEntry(
        "low_balance",
        True,
        {"min_balance": 0},
        "Projected month-end balance below floor",
        category="cashflow",
        thresholds_schema=MinBalanceThresholds,
    ),
    AlertCatalogEntry(
        "overdue_unpaid",
        True,
        None,
        "Bill past due_date and unpaid",
        category="cashflow",
        thresholds_schema=None,
    ),
    AlertCatalogEntry(
        "invoice_above_average",
        True,
        {"pct_above_avg_3m": 20},
        "Card invoice over 3-month average",
        category="spending",
        thresholds_schema=PctAboveAvg3mThresholds,
    ),
    AlertCatalogEntry(
        "category_over_average",
        True,
        {"pct_of_avg_3m": 100},
        "Category spend over 3-month average",
        category="spending",
        thresholds_schema=PctOfAvg3mThresholds,
    ),
    AlertCatalogEntry(
        "idle_personal_spending",
        True,
        {"weeks": 3},
        "No personal/leisure spend for N weeks",
        category="spending",
        thresholds_schema=WeeksThresholds,
    ),
    AlertCatalogEntry(
        "new_subscription",
        True,
        None,
        "New recurring subscription detected",
        category="subscription",
        thresholds_schema=None,
    ),
    AlertCatalogEntry(
        "subscription_overlimit",
        True,
        {"max_per_subcategory": 3},
        "Too many subscriptions in same subcategory",
        category="subscription",
        thresholds_schema=MaxPerSubcategoryThresholds,
    ),
    AlertCatalogEntry(
        "installment_freed_next",
        True,
        None,
        "Card installment ending this month frees value next",
        category="recurring",
        thresholds_schema=None,
    ),
    AlertCatalogEntry(
        "surplus_streak",
        True,
        {"months": 3},
        "Positive surplus streak — investment opportunity",
        category="summary",
        thresholds_schema=MonthsThresholds,
    ),
    AlertCatalogEntry(
        "commitment_ending",
        True,
        {"months_ahead": 3},
        "Long-term commitment ending soon",
        category="recurring",
        thresholds_schema=MonthsAheadThresholds,
    ),
    AlertCatalogEntry(
        "bills_due_today",
        True,
        None,
        "Bills due today reminder",
        category="cashflow",
        thresholds_schema=None,
    ),
    AlertCatalogEntry(
        "invoice_closed",
        True,
        None,
        "Card invoice just closed",
        category="cashflow",
        thresholds_schema=None,
    ),
)


def get_catalog_entry(alert_id: str) -> AlertCatalogEntry | None:
    for entry in ALERT_CATALOG:
        if entry.alert_id == alert_id:
            return entry
    return None
