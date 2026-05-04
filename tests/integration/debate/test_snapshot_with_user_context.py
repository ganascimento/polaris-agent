"""Tests for `Snapshot.with_user_context` immutability + accumulation.

The orchestrator injects new entries when retrieving the user's answers
to `need_info` questions between rounds. The original snapshot must
remain intact (audit trail) and entries accumulate in arrival order.
"""

from __future__ import annotations

from polaris.debate.domain.snapshot import UserSuppliedContext
from tests.integration.debate._factories import make_snapshot


def test_with_user_context_returns_new_instance():
    original = make_snapshot()
    updated = original.with_user_context("how often do you travel?", "twice a year")
    assert updated is not original
    assert original.user_supplied_context.entries == ()


def test_with_user_context_accumulates_in_arrival_order():
    snapshot = make_snapshot()
    s1 = snapshot.with_user_context("q1", "a1")
    s2 = s1.with_user_context("q2", "a2")
    s3 = s2.with_user_context("q3", "a3")
    assert s3.user_supplied_context.entries == (
        ("q1", "a1"),
        ("q2", "a2"),
        ("q3", "a3"),
    )


def test_with_user_context_preserves_other_fields_byte_for_byte():
    snapshot = make_snapshot()
    updated = snapshot.with_user_context("q", "a")
    assert updated.decision_request == snapshot.decision_request
    assert updated.cashflow_projection == snapshot.cashflow_projection
    assert updated.emergency_reserve == snapshot.emergency_reserve
    assert updated.spending_patterns == snapshot.spending_patterns
    assert updated.credit_card_commitments == snapshot.credit_card_commitments
    assert updated.market_assumptions == snapshot.market_assumptions
    assert updated.data_quality == snapshot.data_quality


def test_user_supplied_context_initial_state_is_empty_tuple():
    snapshot = make_snapshot()
    assert snapshot.user_supplied_context == UserSuppliedContext(entries=())
    assert snapshot.user_supplied_context.entries == ()


def test_with_user_context_does_not_mutate_existing_chain():
    snapshot = make_snapshot()
    s1 = snapshot.with_user_context("q1", "a1")
    s2 = s1.with_user_context("q2", "a2")
    assert s1.user_supplied_context.entries == (("q1", "a1"),)
    assert snapshot.user_supplied_context.entries == ()
    assert s2.user_supplied_context.entries == (("q1", "a1"), ("q2", "a2"))
