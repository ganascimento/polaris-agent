"""Tests for `SnapshotBuilder` (pure domain service).

The builder is Python-pure: receives DTOs of pre-aggregated data and
returns a `Snapshot`. Tests construct DTOs by hand — no DB, no LLM.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from polaris.debate.domain.snapshot import (
    EmergencyReserve,
    Snapshot,
    UserSuppliedContext,
)
from tests.integration.debate._factories import (
    make_cashflow_input,
    make_commitments_input,
    make_history_meta,
    make_market_input,
    make_patterns_input,
    make_reserve_input,
    make_snapshot,
)


def test_happy_path_has_no_caveats():
    snapshot = make_snapshot()
    assert isinstance(snapshot, Snapshot)
    assert snapshot.data_quality.caveats == ()
    assert snapshot.data_quality.months_of_history == 12
    assert snapshot.data_quality.has_emergency_reserve_data is True
    assert snapshot.data_quality.has_market_rates is True


def test_snapshot_fields_exactly():
    snapshot = make_snapshot()
    expected_fields = {
        "decision_request",
        "cashflow_projection",
        "affordability_projection",
        "emergency_reserve",
        "spending_patterns",
        "credit_card_commitments",
        "market_assumptions",
        "data_quality",
        "user_supplied_context",
        "income",
    }
    actual_fields = {f.name for f in dataclasses.fields(snapshot)}
    assert actual_fields == expected_fields


def test_affordability_projection_preserved():
    snapshot = make_snapshot()
    first = snapshot.affordability_projection.months[0]
    assert first.expected_income == Decimal("8000.00")
    assert first.fixed_outflows_total == Decimal("3500.00")
    assert first.card_outflows == Decimal("1200.00")
    assert first.new_purchase_installment == Decimal("666.67")
    assert snapshot.affordability_projection.first_affordable_month == "2026-05"


def test_initial_user_supplied_context_is_empty():
    snapshot = make_snapshot()
    assert snapshot.user_supplied_context == UserSuppliedContext(entries=())


def test_cashflow_projection_has_exactly_12_months():
    snapshot = make_snapshot()
    assert len(snapshot.cashflow_projection.months) == 12


def test_cashflow_months_ordered_ascending():
    snapshot = make_snapshot()
    months = [m.reference_month for m in snapshot.cashflow_projection.months]
    assert months == sorted(months)


def test_missing_market_rates_adds_caveat():
    snapshot = make_snapshot(
        market_input=make_market_input(populated=False),
        history_meta=make_history_meta(has_market_rates=False),
    )
    assert ("market_assumptions", "missing_rates") in snapshot.data_quality.caveats
    assert snapshot.market_assumptions.rates == ()


def test_missing_emergency_reserve_adds_caveat_and_neutral_values():
    snapshot = make_snapshot(
        reserve_input=None,  # builder treats None as missing
        history_meta=make_history_meta(has_emergency_reserve_data=False),
    )
    assert ("emergency_reserve", "missing_data") in snapshot.data_quality.caveats
    assert snapshot.emergency_reserve == EmergencyReserve(
        current_value=Decimal("0"),
        target_months=3,
        coverage_months=Decimal("0"),
        coverage_pct=Decimal("0"),
    )


def test_short_history_adds_caveat():
    snapshot = make_snapshot(history_meta=make_history_meta(months_of_history=2))
    assert ("cashflow_projection", "less_than_3_months_history") in snapshot.data_quality.caveats


def test_short_history_exactly_3_months_no_caveat():
    snapshot = make_snapshot(history_meta=make_history_meta(months_of_history=3))
    assert all(c.field != "cashflow_projection" for c in snapshot.data_quality.caveats)


def test_emergency_reserve_coverage_pct_computed():
    snapshot = make_snapshot(
        reserve_input=make_reserve_input(
            current_value=Decimal("6000.00"),
            target_months=3,
            fixed_monthly_avg=Decimal("4000.00"),
        )
    )
    expected_coverage_months = Decimal("6000.00") / Decimal("4000.00")
    expected_pct = (Decimal("6000.00") / (Decimal("3") * Decimal("4000.00"))) * Decimal("100")
    assert snapshot.emergency_reserve.coverage_months == expected_coverage_months
    assert snapshot.emergency_reserve.coverage_pct == expected_pct.quantize(Decimal("0.01"))


def test_emergency_reserve_zero_target_does_not_raise():
    snapshot = make_snapshot(
        reserve_input=make_reserve_input(
            current_value=Decimal("0"),
            target_months=0,
            fixed_monthly_avg=Decimal("0"),
        )
    )
    assert snapshot.emergency_reserve.coverage_pct == Decimal("0")


def test_freed_next_month_sums_purchases_ending_this_month():
    today_month = date(2026, 5, 1).strftime("%Y-%m")
    snapshot = make_snapshot(
        commitments_input=make_commitments_input(freed_purchase_month=today_month)
    )
    assert snapshot.credit_card_commitments.freed_next_month == Decimal("250.00")


def test_freed_next_month_zero_when_no_match():
    snapshot = make_snapshot(commitments_input=make_commitments_input(freed_purchase_month=None))
    assert snapshot.credit_card_commitments.freed_next_month == Decimal("0")


def test_credit_card_total_monthly_sums_active():
    snapshot = make_snapshot()
    expected = sum(
        (p.monthly_value for p in snapshot.credit_card_commitments.active),
        Decimal("0"),
    )
    assert snapshot.credit_card_commitments.total_monthly == expected


def test_market_assumptions_sorted_by_key():
    snapshot = make_snapshot()
    keys = [r.key for r in snapshot.market_assumptions.rates]
    assert keys == sorted(keys)


def test_caveats_have_deterministic_order():
    snapshot = make_snapshot(
        market_input=make_market_input(populated=False),
        reserve_input=None,
        history_meta=make_history_meta(
            months_of_history=1,
            has_emergency_reserve_data=False,
            has_market_rates=False,
        ),
    )
    fields_in_order = [c.field for c in snapshot.data_quality.caveats]
    expected_order = ["cashflow_projection", "emergency_reserve", "market_assumptions"]
    assert fields_in_order == expected_order


def test_snapshot_is_frozen():
    snapshot = make_snapshot()
    with pytest.raises(dataclasses.FrozenInstanceError):
        snapshot.cashflow_projection = None  # type: ignore[misc]


def test_cashflow_projection_value_object_is_frozen():
    snapshot = make_snapshot()
    with pytest.raises(dataclasses.FrozenInstanceError):
        snapshot.cashflow_projection.current_balance = Decimal("999")  # type: ignore[misc]


def test_data_quality_value_object_is_frozen():
    snapshot = make_snapshot()
    with pytest.raises(dataclasses.FrozenInstanceError):
        snapshot.data_quality.caveats = ()  # type: ignore[misc]


def test_builder_is_pure_same_input_same_output():
    args = dict(
        cashflow_input=make_cashflow_input(),
        reserve_input=make_reserve_input(),
        patterns_input=make_patterns_input(),
        commitments_input=make_commitments_input(),
        market_input=make_market_input(),
        history_meta=make_history_meta(),
    )
    a = make_snapshot(**args)
    b = make_snapshot(**args)
    assert a == b


def test_decision_request_preserved_through_builder():
    snapshot = make_snapshot()
    assert snapshot.decision_request.description == "Notebook Dell XPS 15"
    assert snapshot.decision_request.total_value == Decimal("8000.00")
    assert snapshot.decision_request.installments == 12
