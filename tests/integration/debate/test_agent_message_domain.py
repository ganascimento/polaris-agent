from __future__ import annotations

import dataclasses
import json

import pytest

from polaris.debate.domain.agent_message import (
    AgentMessage,
    AgentName,
    Confidence,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.domain.exceptions import AgentMessageInvalidError
from polaris.debate.mapper import AgentMessageMapper
from polaris.debate.schemas.agent_message import AgentMessage as PydanticAgentMessage


def _domain_msg(**overrides) -> AgentMessage:
    base = dict(
        agent=AgentName.conservative,
        round=1,
        stance=Stance.favorable,
        confidence=Confidence.medium,
        key_arguments=("arg1",),
        data_used=("current_balance",),
        responds_to=(),
        conditions=(),
        missing_info=(),
    )
    base.update(overrides)
    return AgentMessage(**base)


def test_domain_is_frozen() -> None:
    msg = _domain_msg()
    with pytest.raises(dataclasses.FrozenInstanceError):
        msg.stance = Stance.against  # type: ignore[misc]


def test_domain_helpers() -> None:
    high = _domain_msg(confidence=Confidence.high)
    assert high.is_high_confidence()
    assert not _domain_msg(confidence=Confidence.medium).is_high_confidence()

    assert _domain_msg().cites_data()
    assert not _domain_msg(data_used=()).cites_data()

    refute_msg = _domain_msg(
        round=2,
        responds_to=(
            RespondsToRef(
                agent=AgentName.quality_of_life, argument_idx=0, type=ResponseType.refute
            ),
        ),
    )
    assert refute_msg.responds_to_refute()

    concede_msg = _domain_msg(
        round=2,
        responds_to=(
            RespondsToRef(
                agent=AgentName.quality_of_life,
                argument_idx=0,
                type=ResponseType.concede,
            ),
        ),
    )
    assert not concede_msg.responds_to_refute()

    need_info = _domain_msg(stance=Stance.need_info, missing_info=("state of phone",))
    assert need_info.requires_user_input()
    assert not _domain_msg().requires_user_input()


def test_mapper_pydantic_to_domain() -> None:
    pyd = PydanticAgentMessage(
        agent="quality_of_life",
        round=1,
        stance="favorable",
        confidence="high",
        key_arguments=["a", "b"],
        data_used=["personal_30d"],
    )
    domain = AgentMessageMapper.to_domain(pyd)
    assert domain.agent is AgentName.quality_of_life
    assert domain.confidence is Confidence.high
    assert domain.key_arguments == ("a", "b")
    assert domain.data_used == ("personal_30d",)


def test_mapper_to_json_round_trip() -> None:
    domain = _domain_msg(
        round=2,
        stance=Stance.against,
        responds_to=(
            RespondsToRef(
                agent=AgentName.investments,
                argument_idx=1,
                type=ResponseType.complement,
            ),
        ),
    )
    payload = AgentMessageMapper.to_json(domain)
    rebuilt = AgentMessageMapper.from_json(payload)
    assert rebuilt == domain


def test_mapper_invalid_payload_raises_wrapped_error() -> None:
    with pytest.raises(AgentMessageInvalidError) as exc:
        AgentMessageMapper.from_json({"stance": "wrong"})
    assert isinstance(exc.value.errors, list)
    assert exc.value.errors


def test_to_json_is_json_serializable() -> None:
    payload = AgentMessageMapper.to_json(_domain_msg())
    json.dumps(payload)


def test_pydantic_to_domain_to_pydantic_round_trip_equality() -> None:
    pyd = PydanticAgentMessage(
        agent="conservative",
        round=2,
        stance="conditional",
        confidence="medium",
        key_arguments=["risk on cashflow"],
        data_used=["current_balance"],
        responds_to=[{"agent": "quality_of_life", "argument_idx": 0, "type": "refute"}],
        conditions=["if balance >= 5000"],
    )
    domain = AgentMessageMapper.to_domain(pyd)
    pyd_again = AgentMessageMapper.to_pydantic(domain)
    assert pyd_again == pyd
