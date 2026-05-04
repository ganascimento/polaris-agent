from __future__ import annotations

import pytest
from pydantic import ValidationError

from polaris.debate.schemas.agent_message import AgentMessage


def _valid_payload(**overrides) -> dict:
    base = {
        "agent": "conservative",
        "round": 1,
        "stance": "favorable",
        "confidence": "medium",
        "key_arguments": ["arg1"],
        "data_used": ["current_balance"],
        "responds_to": [],
        "conditions": [],
        "missing_info": [],
    }
    base.update(overrides)
    return base


def test_valid_message_round_1() -> None:
    msg = AgentMessage.model_validate(_valid_payload())
    assert msg.agent == "conservative"
    assert msg.round == 1
    assert msg.stance == "favorable"


def test_data_used_empty_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        AgentMessage.model_validate(_valid_payload(data_used=[]))
    assert "data_used" in str(exc.value)


def test_responds_to_required_in_round_2() -> None:
    payload = _valid_payload(round=2, responds_to=[], stance="favorable", conditions=[])
    with pytest.raises(ValidationError) as exc:
        AgentMessage.model_validate(payload)
    assert "responds_to" in str(exc.value)


def test_responds_to_required_in_round_3() -> None:
    payload = _valid_payload(round=3, responds_to=[])
    with pytest.raises(ValidationError) as exc:
        AgentMessage.model_validate(payload)
    assert "responds_to" in str(exc.value)


def test_responds_to_optional_in_round_1() -> None:
    msg = AgentMessage.model_validate(_valid_payload(round=1, responds_to=[]))
    assert msg.responds_to == []


def test_conditional_requires_conditions() -> None:
    payload = _valid_payload(stance="conditional", conditions=[])
    with pytest.raises(ValidationError) as exc:
        AgentMessage.model_validate(payload)
    assert "conditions" in str(exc.value)


def test_need_info_requires_missing_info() -> None:
    payload = _valid_payload(stance="need_info", missing_info=[])
    with pytest.raises(ValidationError) as exc:
        AgentMessage.model_validate(payload)
    assert "missing_info" in str(exc.value)


def test_conditions_forbidden_outside_conditional() -> None:
    payload = _valid_payload(stance="favorable", conditions=["x"])
    with pytest.raises(ValidationError) as exc:
        AgentMessage.model_validate(payload)
    assert "conditions" in str(exc.value)


def test_extra_field_forbidden() -> None:
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(_valid_payload(random_extra="x"))


def test_key_arguments_bounds_empty() -> None:
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(_valid_payload(key_arguments=[]))


def test_key_arguments_bounds_too_many() -> None:
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(_valid_payload(key_arguments=["a"] * 6))


def test_responds_to_argument_idx_non_negative() -> None:
    payload = _valid_payload(
        round=2,
        responds_to=[{"agent": "conservative", "argument_idx": -1, "type": "refute"}],
    )
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(payload)


def test_invalid_stance_value() -> None:
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(_valid_payload(stance="random"))


def test_invalid_agent_value() -> None:
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(_valid_payload(agent="bogus"))


def test_invalid_round_value() -> None:
    with pytest.raises(ValidationError):
        AgentMessage.model_validate(_valid_payload(round=4))


def test_round_2_with_responds_to_passes() -> None:
    payload = _valid_payload(
        round=2,
        responds_to=[{"agent": "quality_of_life", "argument_idx": 0, "type": "refute"}],
    )
    msg = AgentMessage.model_validate(payload)
    assert msg.responds_to[0].argument_idx == 0
