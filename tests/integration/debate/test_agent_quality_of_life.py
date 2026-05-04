from __future__ import annotations

import io
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger

from polaris.debate import (
    AgentMessage as DomainAgentMessage,
)
from polaris.debate import (
    AgentMessageInvalidError,
    AgentName,
    AgentVisibility,
    Confidence,
    QualityOfLifeAgent,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.schemas.agent_message import AgentMessage as PydanticAgentMessage
from tests.integration.debate._factories import make_history_meta, make_snapshot


def _valid_pyd(**overrides) -> PydanticAgentMessage:
    base: dict[str, Any] = dict(
        agent="quality_of_life",
        round=1,
        stance="favorable",
        confidence="medium",
        key_arguments=["personal spend low; treat is fine"],
        data_used=["personal_30d", "decision_request.user_intent"],
    )
    base.update(overrides)
    return PydanticAgentMessage.model_validate(base)


def _r1(agent: AgentName, **overrides) -> DomainAgentMessage:
    base: dict[str, Any] = dict(
        agent=agent,
        round=1,
        stance=Stance.favorable,
        confidence=Confidence.medium,
        key_arguments=(f"r1 {agent.value} arg",),
        data_used=("current_balance",),
    )
    base.update(overrides)
    return DomainAgentMessage(**base)


def _r2(agent: AgentName, **overrides) -> DomainAgentMessage:
    base: dict[str, Any] = dict(
        agent=agent,
        round=2,
        stance=Stance.against,
        confidence=Confidence.medium,
        key_arguments=(f"r2 {agent.value} arg",),
        data_used=("coverage_months",),
        responds_to=(
            RespondsToRef(
                agent=AgentName.quality_of_life,
                argument_idx=0,
                type=ResponseType.refute,
            ),
        ),
    )
    base.update(overrides)
    return DomainAgentMessage(**base)


@pytest.fixture()
def llm_factory():
    chat = MagicMock(name="chat")
    return MagicMock(name="factory", return_value=chat)


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def test_round_1_happy_path(llm_factory):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd()
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = QualityOfLifeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.agent is AgentName.quality_of_life
    assert result.round == 1
    llm_factory.assert_called_once_with(role="agent_quality_of_life")


def test_round_2_includes_r1_and_conservative_r2(llm_factory):
    snapshot = make_snapshot()
    r1 = (
        _r1(AgentName.conservative, key_arguments=("r1 cons arg",)),
        _r1(AgentName.quality_of_life, key_arguments=("r1 qol arg",)),
        _r1(AgentName.investments, key_arguments=("r1 inv arg",)),
    )
    cons_r2 = _r2(AgentName.conservative, key_arguments=("cons r2 raises arrears risk",))
    visibility = AgentVisibility(round=2, r1_messages=r1, r2_partial_in_round=(cons_r2,))
    pyd = _valid_pyd(
        round=2,
        responds_to=[{"agent": "conservative", "argument_idx": 0, "type": "refute"}],
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        QualityOfLifeAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)
    user_content = struct_mock.call_args.args[2][1].content
    assert "r1 cons arg" in user_content
    assert "r1 qol arg" in user_content
    assert "r1 inv arg" in user_content
    assert "cons r2 raises arrears risk" in user_content


def test_agent_field_overridden(llm_factory, log_sink):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(agent="investments")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = QualityOfLifeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.agent is AgentName.quality_of_life
    assert "agent override" in log_sink.getvalue()


def test_round_field_overridden(llm_factory):
    snapshot = make_snapshot()
    r1 = (
        _r1(AgentName.conservative),
        _r1(AgentName.quality_of_life),
        _r1(AgentName.investments),
    )
    visibility = AgentVisibility(round=2, r1_messages=r1)
    pyd = _valid_pyd(
        round=3, responds_to=[{"agent": "conservative", "argument_idx": 0, "type": "refute"}]
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = QualityOfLifeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.round == 2


def test_confidence_downgraded_on_critical_caveat(llm_factory):
    snapshot = make_snapshot(history_meta=make_history_meta(months_of_history=1))
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(confidence="high")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = QualityOfLifeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.confidence is Confidence.medium


def test_confidence_high_unchanged_when_only_market_caveat(llm_factory):
    snapshot = make_snapshot(history_meta=make_history_meta(has_market_rates=False))
    critical = {"cashflow_projection", "emergency_reserve"}
    assert not any(c.field in critical for c in snapshot.data_quality.caveats)
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(confidence="high")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = QualityOfLifeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.confidence is Confidence.high


def test_invalid_response_raises_wrapped_error(llm_factory):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)

    def _raise(*_a, **_kw):
        from polaris.debate.mapper import AgentMessageMapper

        AgentMessageMapper.from_json({"stance": "wrong"})

    with patch("polaris.debate.agents._base.structured_output", side_effect=_raise):
        with pytest.raises(AgentMessageInvalidError):
            QualityOfLifeAgent(llm_factory=llm_factory).decide(
                snapshot=snapshot, visibility=visibility
            )


def test_prompt_is_ascii_english():
    assert all(ord(c) < 128 for c in QualityOfLifeAgent.system_prompt)
    text = QualityOfLifeAgent.system_prompt.lower()
    assert "real need" in text
    assert "impulse" in text
    assert "future plans" in text
    assert "current item" in text


def test_prompt_mentions_user_supplied_context():
    assert "user_supplied_context" in QualityOfLifeAgent.system_prompt


def test_qol_does_not_duplicate_logic():
    from polaris.debate.agents._base import BaseAgent

    assert "decide" not in QualityOfLifeAgent.__dict__
    assert issubclass(QualityOfLifeAgent, BaseAgent)
