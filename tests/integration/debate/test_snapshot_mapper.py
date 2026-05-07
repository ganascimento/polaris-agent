"""Tests for `SnapshotMapper.to_json` / `from_json` round-trip.

JSON serialization must preserve `Decimal` precision (encoded as `str`),
ISO-format timestamps/dates, and tuple-as-list collections. Round-trip
preserves equality. Missing required fields raise
`SnapshotDeserializationError`; extra fields are tolerated for
forward-compat.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from polaris.debate.domain.exceptions import SnapshotDeserializationError
from polaris.debate.mapper import SnapshotMapper
from tests.integration.debate._factories import (
    make_history_meta,
    make_market_input,
    make_snapshot,
)


def test_to_json_round_trip_rich_snapshot():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    restored = SnapshotMapper.from_json(payload)
    assert restored == snapshot


def test_to_json_round_trip_with_caveats():
    snapshot = make_snapshot(
        market_input=make_market_input(populated=False),
        reserve_input=None,
        history_meta=make_history_meta(
            months_of_history=1,
            has_emergency_reserve_data=False,
            has_market_rates=False,
        ),
    )
    payload = SnapshotMapper.to_json(snapshot)
    restored = SnapshotMapper.from_json(payload)
    assert restored == snapshot
    assert len(restored.data_quality.caveats) >= 3


def test_to_json_round_trip_after_user_context_injection():
    snapshot = make_snapshot().with_user_context("q1", "a1").with_user_context("q2", "a2")
    payload = SnapshotMapper.to_json(snapshot)
    restored = SnapshotMapper.from_json(payload)
    assert restored == snapshot
    assert restored.user_supplied_context.entries == (("q1", "a1"), ("q2", "a2"))


def test_to_json_is_json_serializable():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    raw = json.dumps(payload)
    assert isinstance(raw, str)
    assert "8000.00" in raw  # decision_request.total_value preserved as string


def test_decimal_encoded_as_string_to_preserve_precision():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    assert isinstance(payload["decision_request"]["total_value"], str)
    assert payload["decision_request"]["total_value"] == "8000.00"


def test_decimal_round_trip_preserves_precision():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    restored = SnapshotMapper.from_json(payload)
    assert restored.decision_request.total_value == Decimal("8000.00")
    assert isinstance(restored.decision_request.total_value, Decimal)


def test_from_json_missing_required_field_raises():
    with pytest.raises(SnapshotDeserializationError) as exc_info:
        SnapshotMapper.from_json({})
    assert "decision_request" in str(exc_info.value)


def test_from_json_extra_field_is_tolerated():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    payload["random_future_field"] = "ignored"
    restored = SnapshotMapper.from_json(payload)
    assert restored == snapshot


def test_from_json_partial_missing_field_raises_with_field_name():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    del payload["emergency_reserve"]
    with pytest.raises(SnapshotDeserializationError) as exc_info:
        SnapshotMapper.from_json(payload)
    assert "emergency_reserve" in str(exc_info.value)


def test_to_json_keys_match_eight_field_contract():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    assert set(payload.keys()) >= {
        "decision_request",
        "cashflow_projection",
        "affordability_projection",
        "emergency_reserve",
        "spending_patterns",
        "credit_card_commitments",
        "market_assumptions",
        "data_quality",
        "user_supplied_context",
    }


def test_affordability_projection_round_trip():
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    first = payload["affordability_projection"]["months"][0]
    assert first["expected_income"] == "8000.00"
    restored = SnapshotMapper.from_json(payload)
    assert restored.affordability_projection == snapshot.affordability_projection


def test_from_dict_without_affordability_falls_back_to_legacy_cashflow():
    """Regression guard: debate_session.snapshot_data persisted before the
    affordability_projection feature must still deserialize. The fallback path
    derives an AffordabilityProjection from CashflowProjection so no debate
    breaks after the migration."""
    snapshot = make_snapshot()
    payload = SnapshotMapper.to_json(snapshot)
    payload.pop("affordability_projection")

    restored = SnapshotMapper.from_json(payload)

    assert restored.affordability_projection.income_source == "legacy_cashflow"
    assert restored.affordability_projection.income_months_considered == 0
    assert len(restored.affordability_projection.months) == len(
        snapshot.cashflow_projection.months
    )
    # Legacy fallback mirrors cashflow values into affordability fields.
    legacy_first = restored.affordability_projection.months[0]
    cashflow_first = snapshot.cashflow_projection.months[0]
    assert legacy_first.reference_month == cashflow_first.reference_month
    assert legacy_first.expected_income == cashflow_first.inflows
    assert legacy_first.fixed_outflows_total == cashflow_first.fixed_outflows
    assert legacy_first.projected_balance_before_purchase == cashflow_first.projected_balance_end
