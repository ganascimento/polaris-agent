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
    ConservativeAgent,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.schemas.agent_message import AgentMessage as PydanticAgentMessage
from tests.integration.debate._factories import make_history_meta, make_snapshot


def _valid_pyd(**overrides) -> PydanticAgentMessage:
    base: dict[str, Any] = dict(
        agent="conservative",
        round=1,
        stance="favorable",
        confidence="medium",
        key_arguments=["balance is healthy"],
        data_used=["current_balance", "coverage_months"],
    )
    base.update(overrides)
    return PydanticAgentMessage.model_validate(base)


def _r1_message(agent: AgentName, **overrides) -> DomainAgentMessage:
    base: dict[str, Any] = dict(
        agent=agent,
        round=1,
        stance=Stance.favorable,
        confidence=Confidence.medium,
        key_arguments=(f"r1 from {agent.value}",),
        data_used=("current_balance",),
    )
    base.update(overrides)
    return DomainAgentMessage(**base)


def _r2_message(agent: AgentName, **overrides) -> DomainAgentMessage:
    base: dict[str, Any] = dict(
        agent=agent,
        round=2,
        stance=Stance.favorable,
        confidence=Confidence.medium,
        key_arguments=(f"r2 from {agent.value}",),
        data_used=("current_balance",),
        responds_to=(
            RespondsToRef(
                agent=AgentName.conservative,
                argument_idx=0,
                type=ResponseType.complement,
            ),
        ),
    )
    base.update(overrides)
    return DomainAgentMessage(**base)


@pytest.fixture()
def llm_factory():
    chat = MagicMock(name="chat")
    factory = MagicMock(name="factory", return_value=chat)
    return factory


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
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        agent = ConservativeAgent(llm_factory=llm_factory)
        result = agent.decide(snapshot=snapshot, visibility=visibility)

    assert result.agent is AgentName.conservative
    assert result.round == 1
    assert result.stance is Stance.favorable
    assert struct_mock.call_count == 1
    llm_factory.assert_called_once_with(role="agent_conservative")


def test_round_2_includes_r1_messages_in_prompt(llm_factory):
    snapshot = make_snapshot()
    r1 = (
        _r1_message(AgentName.conservative, key_arguments=("r1 conservative point",)),
        _r1_message(AgentName.quality_of_life, key_arguments=("r1 qol point",)),
        _r1_message(AgentName.investments, key_arguments=("r1 investments point",)),
    )
    visibility = AgentVisibility(round=2, r1_messages=r1)
    pyd = _valid_pyd(
        round=2,
        responds_to=[{"agent": "quality_of_life", "argument_idx": 0, "type": "refute"}],
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        ConservativeAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)

    sent_messages = struct_mock.call_args.args[2]
    user_content = sent_messages[1].content
    assert "r1 conservative point" in user_content
    assert "r1 qol point" in user_content
    assert "r1 investments point" in user_content


def test_round_2_partial_r2_visible(llm_factory):
    snapshot = make_snapshot()
    r1 = (
        _r1_message(AgentName.conservative),
        _r1_message(AgentName.quality_of_life),
        _r1_message(AgentName.investments),
    )
    qol_r2 = _r2_message(AgentName.quality_of_life, key_arguments=("qol r2 says approve",))
    visibility = AgentVisibility(round=2, r1_messages=r1, r2_partial_in_round=(qol_r2,))
    pyd = _valid_pyd(
        round=2,
        responds_to=[{"agent": "quality_of_life", "argument_idx": 0, "type": "refute"}],
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        ConservativeAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)

    user_content = struct_mock.call_args.args[2][1].content
    assert "qol r2 says approve" in user_content


def test_agent_field_overridden(llm_factory, log_sink):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(agent="quality_of_life")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = ConservativeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )

    assert result.agent is AgentName.conservative
    assert "agent override" in log_sink.getvalue()


def test_round_field_overridden(llm_factory, log_sink):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(
        round=2, responds_to=[{"agent": "quality_of_life", "argument_idx": 0, "type": "refute"}]
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = ConservativeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )

    assert result.round == 1
    assert "round override" in log_sink.getvalue()


def test_confidence_downgraded_on_critical_caveat(llm_factory):
    snapshot = make_snapshot(history_meta=make_history_meta(months_of_history=1))
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(confidence="high")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = ConservativeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )

    assert result.confidence is Confidence.medium


def test_confidence_high_unchanged_when_only_market_caveat(llm_factory):
    snapshot = make_snapshot(
        history_meta=make_history_meta(has_market_rates=False),
    )
    # Sanity: ensure caveats do not include critical fields
    critical = {"cashflow_projection", "emergency_reserve"}
    assert not any(c.field in critical for c in snapshot.data_quality.caveats)

    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(confidence="high")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = ConservativeAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )

    assert result.confidence is Confidence.high


def test_invalid_response_raises_wrapped_error(llm_factory):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)

    def _raise(*_a, **_kw):
        # Simulate a deserialization path: mapper.from_json with bad payload.
        from polaris.debate.mapper import AgentMessageMapper

        AgentMessageMapper.from_json({"stance": "wrong"})
        raise AssertionError("from_json should have raised")

    with patch("polaris.debate.agents._base.structured_output", side_effect=_raise):
        with pytest.raises(AgentMessageInvalidError):
            ConservativeAgent(llm_factory=llm_factory).decide(
                snapshot=snapshot, visibility=visibility
            )


def test_uses_llm_via_wrapper(llm_factory):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd()
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        ConservativeAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)
    # First positional arg is the chat returned by llm_factory.
    chat_arg = struct_mock.call_args.args[0]
    assert chat_arg is llm_factory.return_value


def test_prompt_is_ascii_english():
    assert all(ord(c) < 128 for c in ConservativeAgent.system_prompt)
    text = ConservativeAgent.system_prompt.lower()
    assert "arrears" in text
    assert "emergency reserve" in text
    assert "revolving credit" in text
    assert "volatility" in text


def test_visibility_round_2_requires_r1():
    with pytest.raises(ValueError):
        AgentVisibility(round=2)


def test_visibility_round_3_requires_r2():
    with pytest.raises(ValueError):
        AgentVisibility(
            round=3,
            r1_messages=(_r1_message(AgentName.conservative),),
        )
