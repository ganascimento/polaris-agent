from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from polaris.debate.domain.snapshot import (
    AffordabilityProjection,
    CardCommitment,
    CashflowProjection,
    CategoryAverage,
    CreditCardCommitments,
    DataQuality,
    DataQualityCaveat,
    DecisionRequest,
    EmergencyReserve,
    IncomeContext,
    MarketAssumption,
    MarketAssumptions,
    MonthlyAffordability,
    MonthlyCashflow,
    Snapshot,
    SpendingAnomaly,
    SpendingPatterns,
    UserSuppliedContext,
)


@dataclass(frozen=True)
class _CashflowInput:
    current_balance: Decimal
    months: tuple[MonthlyCashflow, ...]


@dataclass(frozen=True)
class _AffordabilityInput:
    months: tuple[MonthlyAffordability, ...]
    first_affordable_month: str | None
    income_source: str
    income_months_considered: int


@dataclass(frozen=True)
class _ReserveInput:
    current_value: Decimal
    target_months: int
    fixed_monthly_avg: Decimal


@dataclass(frozen=True)
class _PatternsInput:
    categories: tuple[CategoryAverage, ...]
    personal_30d: Decimal
    personal_90d: Decimal
    subscriptions_total_monthly: Decimal
    recent_anomalies: tuple[SpendingAnomaly, ...]


@dataclass(frozen=True)
class _CommitmentsInput:
    active: tuple[CardCommitment, ...]
    total_monthly: Decimal
    freed_next_month: Decimal
    freed_in_3_months: Decimal


@dataclass(frozen=True)
class _MarketInput:
    rates: tuple[MarketAssumption, ...]


@dataclass(frozen=True)
class _HistoryMeta:
    months_of_history: int
    has_emergency_reserve_data: bool
    has_market_rates: bool
    has_spending_patterns_data: bool = False


class SnapshotBuilder:
    @classmethod
    def build(
        cls,
        *,
        decision_request: DecisionRequest,
        cashflow_input: _CashflowInput,
        affordability_input: _AffordabilityInput,
        reserve_input: _ReserveInput | None,
        patterns_input: _PatternsInput,
        commitments_input: _CommitmentsInput,
        market_input: _MarketInput,
        history_meta: _HistoryMeta,
        income: IncomeContext | None = None,
    ) -> Snapshot:
        cashflow_projection = CashflowProjection(
            current_balance=cashflow_input.current_balance,
            months=cashflow_input.months,
        )
        affordability_projection = AffordabilityProjection(
            months=affordability_input.months,
            first_affordable_month=affordability_input.first_affordable_month,
            income_source=affordability_input.income_source,
            income_months_considered=affordability_input.income_months_considered,
        )

        if reserve_input is None:
            emergency_reserve = EmergencyReserve(
                current_value=Decimal("0"),
                target_months=3,
                coverage_months=Decimal("0"),
                coverage_pct=Decimal("0"),
            )
        else:
            rv = reserve_input
            if rv.fixed_monthly_avg == Decimal("0"):
                coverage_months = Decimal("0")
            else:
                coverage_months = rv.current_value / rv.fixed_monthly_avg

            denom = Decimal(rv.target_months) * rv.fixed_monthly_avg
            if denom == Decimal("0"):
                coverage_pct = Decimal("0")
            else:
                coverage_pct = (rv.current_value / denom * Decimal("100")).quantize(Decimal("0.01"))

            emergency_reserve = EmergencyReserve(
                current_value=rv.current_value,
                target_months=rv.target_months,
                coverage_months=coverage_months,
                coverage_pct=coverage_pct,
            )

        spending_patterns = SpendingPatterns(
            categories=patterns_input.categories,
            personal_30d=patterns_input.personal_30d,
            personal_90d=patterns_input.personal_90d,
            subscriptions_total_monthly=patterns_input.subscriptions_total_monthly,
            recent_anomalies=patterns_input.recent_anomalies,
        )

        credit_card_commitments = CreditCardCommitments(
            active=commitments_input.active,
            total_monthly=commitments_input.total_monthly,
            freed_next_month=commitments_input.freed_next_month,
            freed_in_3_months=commitments_input.freed_in_3_months,
        )

        market_assumptions = MarketAssumptions(
            rates=tuple(sorted(market_input.rates, key=lambda r: r.key)),
        )

        caveats: list[DataQualityCaveat] = []
        if history_meta.months_of_history < 3:
            caveats.append(
                DataQualityCaveat(field="cashflow_projection", reason="less_than_3_months_history")
            )
        if not history_meta.has_emergency_reserve_data:
            caveats.append(DataQualityCaveat(field="emergency_reserve", reason="missing_data"))
        if not history_meta.has_market_rates:
            caveats.append(DataQualityCaveat(field="market_assumptions", reason="missing_rates"))

        data_quality = DataQuality(
            caveats=tuple(caveats),
            months_of_history=history_meta.months_of_history,
            has_emergency_reserve_data=history_meta.has_emergency_reserve_data,
            has_market_rates=history_meta.has_market_rates,
            has_spending_patterns_data=history_meta.has_spending_patterns_data,
        )

        income_ctx = income or IncomeContext(
            monthly_income=Decimal("0"),
            source="missing",
            effective_date=None,
            days_since=None,
        )

        return Snapshot(
            decision_request=decision_request,
            cashflow_projection=cashflow_projection,
            affordability_projection=affordability_projection,
            emergency_reserve=emergency_reserve,
            spending_patterns=spending_patterns,
            credit_card_commitments=credit_card_commitments,
            market_assumptions=market_assumptions,
            data_quality=data_quality,
            user_supplied_context=UserSuppliedContext(entries=()),
            income=income_ctx,
        )
