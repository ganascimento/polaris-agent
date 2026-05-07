from __future__ import annotations

from polaris.debate.domain.agent_message import (
    AgentMessage,
    AgentName,
    Confidence,
    Stance,
)
from polaris.debate.domain.services.confidence_guard import apply_data_quality_guard
from polaris.debate.domain.snapshot import DataQuality, DataQualityCaveat


def _msg(confidence: Confidence) -> AgentMessage:
    return AgentMessage(
        agent=AgentName.conservative,
        round=1,
        stance=Stance.favorable,
        confidence=confidence,
        key_arguments=("arg1",),
        data_used=("current_balance",),
    )


def _dq(*caveat_fields: str) -> DataQuality:
    return DataQuality(
        caveats=tuple(DataQualityCaveat(field=f, reason="r") for f in caveat_fields),
        months_of_history=12,
        has_emergency_reserve_data=True,
        has_market_rates=True,
    )


def test_high_confidence_with_critical_caveat_downgrades() -> None:
    msg = _msg(Confidence.high)
    out = apply_data_quality_guard(msg, _dq("cashflow_projection"))
    assert out.confidence is Confidence.medium
    assert out is not msg


def test_high_confidence_with_emergency_reserve_caveat_unchanged() -> None:
    """`emergency_reserve` is currently a stub feature; surfacing its absence as
    a critical caveat would cap every verdict at medium. See judge.py:
    _CRITICAL_CAVEAT_FIELDS for the rationale."""
    msg = _msg(Confidence.high)
    out = apply_data_quality_guard(msg, _dq("emergency_reserve"))
    assert out is msg


def test_high_confidence_with_market_caveat_unchanged() -> None:
    msg = _msg(Confidence.high)
    out = apply_data_quality_guard(msg, _dq("market_assumptions"))
    assert out is msg


def test_medium_confidence_unchanged() -> None:
    msg = _msg(Confidence.medium)
    out = apply_data_quality_guard(msg, _dq("cashflow_projection"))
    assert out is msg


def test_low_confidence_unchanged() -> None:
    msg = _msg(Confidence.low)
    out = apply_data_quality_guard(msg, _dq("cashflow_projection"))
    assert out is msg


def test_no_caveats_unchanged() -> None:
    msg = _msg(Confidence.high)
    out = apply_data_quality_guard(msg, _dq())
    assert out is msg


def test_returns_new_instance_when_downgraded_preserves_other_fields() -> None:
    msg = _msg(Confidence.high)
    out = apply_data_quality_guard(msg, _dq("cashflow_projection"))
    assert out.agent == msg.agent
    assert out.round == msg.round
    assert out.stance == msg.stance
    assert out.key_arguments == msg.key_arguments
    assert out.data_used == msg.data_used
