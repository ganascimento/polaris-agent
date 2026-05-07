"""Test factories for debate snapshot fixtures.

Builds default/parametrized inputs for `SnapshotBuilder.build` and direct
construction of `Snapshot` value objects. Centralizes the boilerplate so
each test only overrides what it cares about.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from polaris.debate.domain.services.snapshot_builder import (
    SnapshotBuilder,
    _AffordabilityInput,
    _CashflowInput,
    _CommitmentsInput,
    _HistoryMeta,
    _MarketInput,
    _PatternsInput,
    _ReserveInput,
)
from polaris.debate.domain.snapshot import (
    CardCommitment,
    CategoryAverage,
    DecisionRequest,
    MarketAssumption,
    MonthlyAffordability,
    MonthlyCashflow,
    Snapshot,
    SpendingAnomaly,
)

_TODAY = date(2026, 5, 1)

_SENTINEL: Any = object()  # distinguishes "not provided" from explicit None


def make_decision_request(**overrides) -> DecisionRequest:
    defaults = dict(
        description="Notebook Dell XPS 15",
        total_value=Decimal("8000.00"),
        installments=12,
        installment_value=Decimal("666.67"),
        intended_date=_TODAY,
        user_intent="upgrade work machine",
    )
    defaults.update(overrides)
    return DecisionRequest(**defaults)


def make_cashflow_input(
    *, months_count: int = 12, current_balance: Decimal = Decimal("5000.00")
) -> _CashflowInput:
    months = tuple(
        MonthlyCashflow(
            reference_month=f"2026-{m:02d}",
            inflows=Decimal("8000.00"),
            fixed_outflows=Decimal("3500.00"),
            card_outflows=Decimal("1200.00"),
            projected_balance_end=current_balance + Decimal(i + 1) * Decimal("3300.00"),
        )
        for i, m in enumerate(range(5, 5 + months_count))
    )
    return _CashflowInput(current_balance=current_balance, months=months)


def make_affordability_input(
    *,
    months_count: int = 12,
    expected_income: Decimal = Decimal("8000.00"),
    fixed_outflows: Decimal = Decimal("3500.00"),
    card_outflows: Decimal = Decimal("1200.00"),
    installment: Decimal = Decimal("666.67"),
) -> _AffordabilityInput:
    months = tuple(
        MonthlyAffordability(
            reference_month=f"2026-{m:02d}",
            observed_inflows=expected_income,
            expected_income=expected_income,
            fixed_outflows_total=fixed_outflows,
            fixed_outflows_paid=Decimal("0"),
            fixed_outflows_open=fixed_outflows,
            card_outflows=card_outflows,
            new_purchase_installment=installment,
            free_cashflow_before_purchase=expected_income - fixed_outflows - card_outflows,
            free_cashflow_after_purchase=expected_income
            - fixed_outflows
            - card_outflows
            - installment,
            projected_balance_before_purchase=Decimal("5000.00"),
            projected_balance_after_purchase=Decimal("5000.00") - installment,
        )
        for m in range(5, 5 + months_count)
    )
    first_affordable = next(
        (
            m.reference_month
            for m in months
            if m.free_cashflow_after_purchase >= Decimal("0")
        ),
        None,
    )
    return _AffordabilityInput(
        months=months,
        first_affordable_month=first_affordable,
        income_source="observed_recent_inflows",
        income_months_considered=3,
    )


def make_reserve_input(
    *,
    current_value: Decimal = Decimal("12000.00"),
    target_months: int = 3,
    fixed_monthly_avg: Decimal = Decimal("4000.00"),
) -> _ReserveInput:
    return _ReserveInput(
        current_value=current_value,
        target_months=target_months,
        fixed_monthly_avg=fixed_monthly_avg,
    )


def make_patterns_input() -> _PatternsInput:
    categories = (
        CategoryAverage(category="leisure", avg_30d=Decimal("400.00"), avg_90d=Decimal("450.00")),
        CategoryAverage(category="food", avg_30d=Decimal("1200.00"), avg_90d=Decimal("1100.00")),
    )
    return _PatternsInput(
        categories=categories,
        personal_30d=Decimal("400.00"),
        personal_90d=Decimal("450.00"),
        subscriptions_total_monthly=Decimal("180.00"),
        recent_anomalies=(
            SpendingAnomaly(
                category="restaurants",
                reference_month="2026-04",
                value=Decimal("1500.00"),
                pct_above_avg=Decimal("60.00"),
            ),
        ),
    )


def make_commitments_input(*, freed_purchase_month: str | None = None) -> _CommitmentsInput:
    purchases = [
        CardCommitment(
            purchase_id="p-1",
            card_nickname="Nubank",
            description="iPhone",
            monthly_value=Decimal("500.00"),
            installments_remaining=4,
            last_installment_month="2026-08",
        ),
    ]
    if freed_purchase_month is not None:
        purchases.append(
            CardCommitment(
                purchase_id="p-2",
                card_nickname="Itau",
                description="Sofa",
                monthly_value=Decimal("250.00"),
                installments_remaining=1,
                last_installment_month=freed_purchase_month,
            )
        )
    total = sum((p.monthly_value for p in purchases), Decimal("0"))
    freed_next = sum(
        (
            p.monthly_value
            for p in purchases
            if p.last_installment_month == _TODAY.strftime("%Y-%m")
        ),
        Decimal("0"),
    )
    freed_in_3 = sum(
        (p.monthly_value for p in purchases if p.last_installment_month <= "2026-07"),
        Decimal("0"),
    )
    return _CommitmentsInput(
        active=tuple(purchases),
        total_monthly=total,
        freed_next_month=freed_next,
        freed_in_3_months=freed_in_3,
    )


def make_market_input(*, populated: bool = True) -> _MarketInput:
    if not populated:
        return _MarketInput(rates=())
    rates = (
        MarketAssumption(
            key="cdi_yearly",
            value=Decimal("11.50"),
            unit="%/year",
            updated_at=datetime(2026, 4, 30, 12, 0, tzinfo=UTC),
        ),
        MarketAssumption(
            key="inflation_yearly",
            value=Decimal("4.50"),
            unit="%/year",
            updated_at=datetime(2026, 4, 30, 12, 0, tzinfo=UTC),
        ),
        MarketAssumption(
            key="selic_yearly",
            value=Decimal("11.75"),
            unit="%/year",
            updated_at=datetime(2026, 4, 30, 12, 0, tzinfo=UTC),
        ),
        MarketAssumption(
            key="user_benchmark_pct_of_cdi",
            value=Decimal("100.00"),
            unit="pct_of_cdi",
            updated_at=datetime(2026, 4, 30, 12, 0, tzinfo=UTC),
        ),
    )
    return _MarketInput(rates=rates)


def make_history_meta(
    *,
    months_of_history: int = 12,
    has_emergency_reserve_data: bool = True,
    has_market_rates: bool = True,
    has_spending_patterns_data: bool = True,
) -> _HistoryMeta:
    return _HistoryMeta(
        months_of_history=months_of_history,
        has_emergency_reserve_data=has_emergency_reserve_data,
        has_market_rates=has_market_rates,
        has_spending_patterns_data=has_spending_patterns_data,
    )


def make_snapshot(
    *,
    decision_request: DecisionRequest | None = None,
    cashflow_input: _CashflowInput | None = None,
    affordability_input: _AffordabilityInput | None = None,
    reserve_input: _ReserveInput | None = _SENTINEL,
    patterns_input: _PatternsInput | None = None,
    commitments_input: _CommitmentsInput | None = None,
    market_input: _MarketInput | None = None,
    history_meta: _HistoryMeta | None = None,
) -> Snapshot:
    return SnapshotBuilder.build(
        decision_request=decision_request or make_decision_request(),
        cashflow_input=cashflow_input or make_cashflow_input(),
        affordability_input=affordability_input or make_affordability_input(),
        reserve_input=make_reserve_input() if reserve_input is _SENTINEL else reserve_input,
        patterns_input=patterns_input or make_patterns_input(),
        commitments_input=commitments_input or make_commitments_input(),
        market_input=market_input or make_market_input(),
        history_meta=history_meta or make_history_meta(),
    )


def replace_decision(snapshot: Snapshot, **overrides) -> Snapshot:
    return replace(snapshot, decision_request=replace(snapshot.decision_request, **overrides))
