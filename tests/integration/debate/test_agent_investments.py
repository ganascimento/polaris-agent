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
    InvestmentsAgent,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.schemas.agent_message import AgentMessage as PydanticAgentMessage
from tests.integration.debate._factories import (
    make_history_meta,
    make_market_input,
    make_snapshot,
)


def _valid_pyd(**overrides) -> PydanticAgentMessage:
    base: dict[str, Any] = dict(
        agent="investments",
        round=1,
        stance="against",
        confidence="medium",
        key_arguments=[
            "R$ 8000 today is approximately R$ 13772 in 5 years at 11.5%/year",
            "opportunity cost is high vs. effective fixed-income rate",
        ],
        data_used=[
            "current_balance",
            "market_assumptions.cdi_yearly",
            "market_assumptions.inflation_yearly",
        ],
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
                agent=AgentName.investments,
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
        result = InvestmentsAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.agent is AgentName.investments
    assert result.round == 1
    assert result.stance is Stance.against
    llm_factory.assert_called_once_with(role="agent_investments")


def test_round_2_includes_r1_and_two_r2(llm_factory):
    snapshot = make_snapshot()
    r1 = (
        _r1(AgentName.conservative, key_arguments=("r1 cons arg",)),
        _r1(AgentName.quality_of_life, key_arguments=("r1 qol arg",)),
        _r1(AgentName.investments, key_arguments=("r1 inv arg",)),
    )
    cons_r2 = _r2(AgentName.conservative, key_arguments=("cons r2 arrears risk",))
    qol_r2 = _r2(AgentName.quality_of_life, key_arguments=("qol r2 displaces plan",))
    visibility = AgentVisibility(
        round=2,
        r1_messages=r1,
        r2_partial_in_round=(cons_r2, qol_r2),
    )
    pyd = _valid_pyd(
        round=2,
        responds_to=[{"agent": "quality_of_life", "argument_idx": 0, "type": "refute"}],
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        InvestmentsAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)
    user_content = struct_mock.call_args.args[2][1].content
    assert "r1 cons arg" in user_content
    assert "r1 qol arg" in user_content
    assert "r1 inv arg" in user_content
    assert "cons r2 arrears risk" in user_content
    assert "qol r2 displaces plan" in user_content


def test_market_assumptions_in_prompt(llm_factory):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd()
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd) as struct_mock:
        InvestmentsAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)
    user_content = struct_mock.call_args.args[2][1].content
    assert "cdi_yearly" in user_content
    assert "selic_yearly" in user_content
    assert "inflation_yearly" in user_content
    assert "user_benchmark_pct_of_cdi" in user_content


def test_market_assumptions_empty_does_not_crash(llm_factory):
    snapshot = make_snapshot(market_input=make_market_input(populated=False))
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(confidence="medium")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = InvestmentsAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.agent is AgentName.investments


def test_agent_field_overridden(llm_factory, log_sink):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(agent="conservative")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = InvestmentsAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.agent is AgentName.investments
    assert "agent override" in log_sink.getvalue()


def test_round_field_overridden(llm_factory, log_sink):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(
        round=2, responds_to=[{"agent": "conservative", "argument_idx": 0, "type": "refute"}]
    )
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = InvestmentsAgent(llm_factory=llm_factory).decide(
            snapshot=snapshot, visibility=visibility
        )
    assert result.round == 1
    assert "round override" in log_sink.getvalue()


def test_confidence_downgraded_on_critical_caveat(llm_factory):
    snapshot = make_snapshot(history_meta=make_history_meta(months_of_history=1))
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd(confidence="high")
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        result = InvestmentsAgent(llm_factory=llm_factory).decide(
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
        result = InvestmentsAgent(llm_factory=llm_factory).decide(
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
            InvestmentsAgent(llm_factory=llm_factory).decide(
                snapshot=snapshot, visibility=visibility
            )


def test_logs_to_llm_usage_with_correct_role(llm_factory):
    snapshot = make_snapshot()
    visibility = AgentVisibility(round=1)
    pyd = _valid_pyd()
    with patch("polaris.debate.agents._base.structured_output", return_value=pyd):
        InvestmentsAgent(llm_factory=llm_factory).decide(snapshot=snapshot, visibility=visibility)
    llm_factory.assert_called_once_with(role="agent_investments")


def test_prompt_is_ascii_english():
    assert all(ord(c) < 128 for c in InvestmentsAgent.system_prompt)


def test_prompt_mentions_market_keys():
    prompt = InvestmentsAgent.system_prompt
    assert "cdi_yearly" in prompt
    assert "selic_yearly" in prompt
    assert "inflation_yearly" in prompt
    assert "user_benchmark_pct_of_cdi" in prompt


def test_prompt_mentions_comparatives():
    prompt = InvestmentsAgent.system_prompt.lower()
    assert "years" in prompt
    assert "%/year" in prompt or "% per year" in prompt


def test_prompt_mentions_focus_signals():
    prompt = InvestmentsAgent.system_prompt.lower()
    assert "expected return" in prompt
    assert "macro" in prompt
    assert "future value" in prompt or "time value" in prompt
    assert "opportunity" in prompt


def test_prompt_signals_market_caveat_downgrade():
    prompt = InvestmentsAgent.system_prompt
    assert "has_market_rates" in prompt


def test_does_not_duplicate_logic():
    from polaris.debate.agents._base import BaseAgent

    assert "decide" not in InvestmentsAgent.__dict__
    assert issubclass(InvestmentsAgent, BaseAgent)
