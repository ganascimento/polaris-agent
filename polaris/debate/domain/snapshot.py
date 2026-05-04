from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple


@dataclass(frozen=True)
class DecisionRequest:
    description: str
    total_value: Decimal
    installments: int
    installment_value: Decimal | None
    intended_date: date | None
    user_intent: str | None


@dataclass(frozen=True)
class MonthlyCashflow:
    reference_month: str  # YYYY-MM
    inflows: Decimal
    fixed_outflows: Decimal
    card_outflows: Decimal
    projected_balance_end: Decimal


@dataclass(frozen=True)
class CashflowProjection:
    current_balance: Decimal
    months: tuple[MonthlyCashflow, ...]


@dataclass(frozen=True)
class EmergencyReserve:
    current_value: Decimal
    target_months: int
    coverage_months: Decimal
    coverage_pct: Decimal


@dataclass(frozen=True)
class CategoryAverage:
    category: str
    avg_30d: Decimal
    avg_90d: Decimal


@dataclass(frozen=True)
class SpendingAnomaly:
    category: str
    reference_month: str
    value: Decimal
    pct_above_avg: Decimal


@dataclass(frozen=True)
class SpendingPatterns:
    categories: tuple[CategoryAverage, ...]
    personal_30d: Decimal
    personal_90d: Decimal
    subscriptions_total_monthly: Decimal
    recent_anomalies: tuple[SpendingAnomaly, ...]


@dataclass(frozen=True)
class CardCommitment:
    purchase_id: str
    card_nickname: str
    description: str
    monthly_value: Decimal
    installments_remaining: int
    last_installment_month: str


@dataclass(frozen=True)
class CreditCardCommitments:
    active: tuple[CardCommitment, ...]
    total_monthly: Decimal
    freed_next_month: Decimal
    freed_in_3_months: Decimal


@dataclass(frozen=True)
class MarketAssumption:
    key: str
    value: Decimal
    unit: str
    updated_at: datetime


@dataclass(frozen=True)
class MarketAssumptions:
    rates: tuple[MarketAssumption, ...]


class DataQualityCaveat(NamedTuple):
    field: str
    reason: str


@dataclass(frozen=True)
class DataQuality:
    caveats: tuple[DataQualityCaveat, ...]
    months_of_history: int
    has_emergency_reserve_data: bool
    has_market_rates: bool


@dataclass(frozen=True)
class UserSuppliedContext:
    entries: tuple[tuple[str, str], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Snapshot:
    decision_request: DecisionRequest
    cashflow_projection: CashflowProjection
    emergency_reserve: EmergencyReserve
    spending_patterns: SpendingPatterns
    credit_card_commitments: CreditCardCommitments
    market_assumptions: MarketAssumptions
    data_quality: DataQuality
    user_supplied_context: UserSuppliedContext

    def with_user_context(self, question: str, answer: str) -> Snapshot:
        new_ctx = UserSuppliedContext(
            entries=self.user_supplied_context.entries + ((question, answer),)
        )
        return dataclasses.replace(self, user_supplied_context=new_ctx)
