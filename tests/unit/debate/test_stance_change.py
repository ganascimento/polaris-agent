from __future__ import annotations

from polaris.debate.domain.agent_message import (
    AgentMessage,
    AgentName,
    Confidence,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.domain.services._stance_change import detect_stance_change_with_refute


def _msg(
    agent: AgentName,
    *,
    round: int,
    stance: Stance,
    responds_to: tuple[RespondsToRef, ...] = (),
) -> AgentMessage:
    return AgentMessage(
        agent=agent,
        round=round,
        stance=stance,
        confidence=Confidence.medium,
        key_arguments=("a",),
        data_used=("current_balance",),
        responds_to=responds_to,
    )


def _r1():
    return (
        _msg(AgentName.conservative, round=1, stance=Stance.against),
        _msg(AgentName.quality_of_life, round=1, stance=Stance.favorable),
        _msg(AgentName.investments, round=1, stance=Stance.against),
    )


def test_no_change_returns_false():
    r1 = _r1()
    r2 = (
        _msg(
            AgentName.conservative,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.refute),),
        ),
        _msg(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.conservative, 0, ResponseType.concede),),
        ),
        _msg(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.refute),),
        ),
    )
    assert detect_stance_change_with_refute(r1, r2) is False


def test_change_without_refute_returns_false():
    r1 = _r1()
    r2 = (
        _msg(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,  # changed
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
        _msg(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.investments, 0, ResponseType.concede),),
        ),
        _msg(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.complement),),
        ),
    )
    assert detect_stance_change_with_refute(r1, r2) is False


def test_change_with_refute_targeting_changer_returns_true():
    r1 = _r1()
    r2 = (
        _msg(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,  # changed
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
        _msg(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.conservative, 0, ResponseType.refute),),
        ),
        _msg(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
    )
    assert detect_stance_change_with_refute(r1, r2) is True


def test_change_with_refute_targeting_other_returns_false():
    r1 = _r1()
    r2 = (
        _msg(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,  # changed
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
        _msg(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.investments, 0, ResponseType.refute),),
        ),
        _msg(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
    )
    assert detect_stance_change_with_refute(r1, r2) is False


def test_tolerant_to_missing_agent_in_r2():
    r1 = _r1()
    r2 = (
        _msg(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
        _msg(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.conservative, 0, ResponseType.refute),),
        ),
    )
    assert detect_stance_change_with_refute(r1, r2) is True


def test_empty_inputs_return_false():
    assert detect_stance_change_with_refute((), ()) is False
    assert detect_stance_change_with_refute(_r1(), ()) is False
    assert detect_stance_change_with_refute((), _r1()) is False
