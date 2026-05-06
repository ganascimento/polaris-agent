from __future__ import annotations

import io
import time

import pytest
from loguru import logger
from sqlalchemy.orm import Session

from polaris.debate import (
    AgentMessageInvalidError,
    AgentMessageMapper,
    AgentName,
    DebateService,
    DebateSessionRepository,
    RespondsToRef,
    ResponseType,
    Round2Result,
    Round2Runner,
    Stance,
)
from tests.integration.debate._factories import make_snapshot
from tests.integration.debate._fake_agent import make_fake_agent, make_message


def _ok(agent: AgentName, **overrides):
    if "responds_to" not in overrides:
        overrides["responds_to"] = (
            RespondsToRef(
                agent=AgentName.conservative
                if agent != AgentName.conservative
                else AgentName.quality_of_life,
                argument_idx=0,
                type=ResponseType.refute,
            ),
        )
    overrides.setdefault("round", 2)

    def _b(snapshot, visibility):
        return make_message(agent, **overrides)

    return _b


def _raise_invalid():
    def _b(snapshot, visibility):
        raise AgentMessageInvalidError(errors=[{"loc": "data_used", "msg": "empty"}])

    return _b


def _raise_runtime(msg: str = "boom"):
    def _b(snapshot, visibility):
        raise RuntimeError(msg)

    return _b


def _slow(agent: AgentName, seconds: float):
    def _b(snapshot, visibility):
        time.sleep(seconds)
        return make_message(
            agent,
            round=2,
            responds_to=(
                RespondsToRef(
                    agent=AgentName.conservative
                    if agent != AgentName.conservative
                    else AgentName.quality_of_life,
                    argument_idx=0,
                    type=ResponseType.refute,
                ),
            ),
        )

    return _b


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _three_ok():
    return (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_ok(AgentName.conservative)),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )


def _r1_msgs(
    *, conservative_stance=Stance.against, qol_stance=Stance.favorable, inv_stance=Stance.against
):
    return (
        make_message(AgentName.conservative, round=1, stance=conservative_stance),
        make_message(AgentName.quality_of_life, round=1, stance=qol_stance),
        make_message(AgentName.investments, round=1, stance=inv_stance),
    )


def test_runs_in_fixed_order():
    snapshot = make_snapshot()
    timestamps: dict[AgentName, float] = {}

    def _record(agent: AgentName, **overrides):
        rt = (
            RespondsToRef(
                agent=AgentName.conservative
                if agent != AgentName.conservative
                else AgentName.quality_of_life,
                argument_idx=0,
                type=ResponseType.refute,
            ),
        )

        def _b(snapshot, visibility):
            timestamps[agent] = time.perf_counter()
            time.sleep(0.05)
            return make_message(agent, round=2, responds_to=rt)

        return _b

    agents = (
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_record(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_record(AgentName.investments)),
        make_fake_agent(
            agent_name=AgentName.conservative, behavior=_record(AgentName.conservative)
        ),
    )
    Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=_r1_msgs())
    assert timestamps[AgentName.conservative] < timestamps[AgentName.quality_of_life]
    assert timestamps[AgentName.quality_of_life] < timestamps[AgentName.investments]


def test_visibility_per_agent():
    snapshot = make_snapshot()
    r1 = _r1_msgs()
    agents = _three_ok()
    by_name = {a.agent_name: a for a in agents}
    Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=r1)
    assert len(by_name[AgentName.conservative].calls[0].r2_partial_in_round) == 0
    assert len(by_name[AgentName.quality_of_life].calls[0].r2_partial_in_round) == 1
    assert len(by_name[AgentName.investments].calls[0].r2_partial_in_round) == 2
    for a in agents:
        assert a.calls[0].r1_messages == r1
        assert a.calls[0].round == 2


def test_runs_sequentially_not_in_parallel():
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(
            agent_name=AgentName.conservative, behavior=_slow(AgentName.conservative, 0.5)
        ),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_slow(AgentName.quality_of_life, 0.5)
        ),
        make_fake_agent(
            agent_name=AgentName.investments, behavior=_slow(AgentName.investments, 0.5)
        ),
    )
    start = time.perf_counter()
    Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=_r1_msgs())
    elapsed = time.perf_counter() - start
    assert elapsed >= 1.4, f"expected sequential >= 1.4s, got {elapsed:.2f}s"


def test_missing_responds_to_becomes_failure(log_sink):
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(
            agent_name=AgentName.conservative,
            behavior=lambda s, v: make_message(AgentName.conservative, round=2, responds_to=()),
        ),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    by_name = {a.agent_name: a for a in agents}
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=_r1_msgs())
    assert any(f.reason == "missing_responds_to" for f in result.failures)
    assert by_name[AgentName.quality_of_life].calls[0].r2_partial_in_round == ()
    assert "WARNING" in log_sink.getvalue()


def test_invalid_message_becomes_failure():
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_invalid()),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=_r1_msgs())
    assert len(result.failures) == 1
    assert result.failures[0].reason == "invalid"


def test_arbitrary_exception_becomes_failure():
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_runtime("kaboom")),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=_r1_msgs())
    assert any(f.reason == "exception" and "kaboom" in f.detail for f in result.failures)


def test_no_retry_on_failure():
    snapshot = make_snapshot()
    fake = make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_invalid())
    others = (
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    Round2Runner(agents=(fake,) + others).run(snapshot=snapshot, r1_messages=_r1_msgs())
    assert len(fake.calls) == 1


def test_should_run_r3_false_when_all_stances_unchanged():
    snapshot = make_snapshot()
    r1 = _r1_msgs()  # cons=against, qol=favorable, inv=against

    def _stable(agent, stance):
        rt = (
            RespondsToRef(
                agent=AgentName.quality_of_life, argument_idx=0, type=ResponseType.concede
            ),
        )

        def _b(s, v):
            return make_message(agent, round=2, stance=stance, responds_to=rt)

        return _b

    agents = (
        make_fake_agent(
            agent_name=AgentName.conservative,
            behavior=_stable(AgentName.conservative, Stance.against),
        ),
        make_fake_agent(
            agent_name=AgentName.quality_of_life,
            behavior=_stable(AgentName.quality_of_life, Stance.favorable),
        ),
        make_fake_agent(
            agent_name=AgentName.investments,
            behavior=_stable(AgentName.investments, Stance.against),
        ),
    )
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=r1)
    assert result.should_run_r3 is False


def test_should_run_r3_false_when_stance_changed_but_no_refute():
    snapshot = make_snapshot()
    r1 = _r1_msgs()

    def _changer(agent, stance):
        rt = (
            RespondsToRef(
                agent=AgentName.quality_of_life, argument_idx=0, type=ResponseType.concede
            ),
        )

        def _b(s, v):
            return make_message(agent, round=2, stance=stance, responds_to=rt)

        return _b

    agents = (
        make_fake_agent(
            agent_name=AgentName.conservative,
            behavior=_changer(AgentName.conservative, Stance.favorable),  # changed
        ),
        make_fake_agent(
            agent_name=AgentName.quality_of_life,
            behavior=_changer(AgentName.quality_of_life, Stance.favorable),
        ),
        make_fake_agent(
            agent_name=AgentName.investments,
            behavior=_changer(AgentName.investments, Stance.against),
        ),
    )
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=r1)
    assert result.should_run_r3 is False


def test_should_run_r3_true_when_stance_changed_and_refute_targets_changer():
    snapshot = make_snapshot()
    r1 = _r1_msgs()

    def cons_change(s, v):
        return make_message(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,
            responds_to=(
                RespondsToRef(
                    agent=AgentName.quality_of_life,
                    argument_idx=0,
                    type=ResponseType.concede,
                ),
            ),
        )

    def qol_refute_cons(s, v):
        return make_message(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=(
                RespondsToRef(
                    agent=AgentName.conservative,
                    argument_idx=0,
                    type=ResponseType.refute,
                ),
            ),
        )

    def inv_stable(s, v):
        return make_message(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(
                RespondsToRef(
                    agent=AgentName.quality_of_life,
                    argument_idx=0,
                    type=ResponseType.concede,
                ),
            ),
        )

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=cons_change),
        make_fake_agent(agent_name=AgentName.quality_of_life, behavior=qol_refute_cons),
        make_fake_agent(agent_name=AgentName.investments, behavior=inv_stable),
    )
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=r1)
    assert result.should_run_r3 is True


def test_should_run_r3_tolerant_to_missing_agents():
    snapshot = make_snapshot()
    r1 = _r1_msgs()[:2]  # only 2 in r1

    def _b(agent):
        rt = (
            RespondsToRef(
                agent=AgentName.quality_of_life, argument_idx=0, type=ResponseType.concede
            ),
        )

        def _impl(s, v):
            return make_message(agent, round=2, responds_to=rt)

        return _impl

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_b(AgentName.conservative)),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_b(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_b(AgentName.investments)),
    )
    result = Round2Runner(agents=agents).run(snapshot=snapshot, r1_messages=r1)
    assert result.should_run_r3 is False


def test_runner_accepts_agents_in_any_order_but_executes_in_fixed_order():
    snapshot = make_snapshot()
    agents = _three_ok()
    runner = Round2Runner(agents=(agents[2], agents[0], agents[1]))  # any order
    result = runner.run(snapshot=snapshot, r1_messages=_r1_msgs())
    assert [m.agent for m in result.messages] == [
        AgentName.conservative,
        AgentName.quality_of_life,
        AgentName.investments,
    ]


# ---- DebateService.run_round_2 ----


def _create_debate_with_r1(session: Session) -> str:
    repo = DebateSessionRepository(session)
    snapshot = make_snapshot()
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=snapshot)
    debate.r1_messages = [AgentMessageMapper.to_json(m) for m in _r1_msgs()]
    repo.save(debate)
    session.commit()
    return debate.id


def test_run_round_2_persists_to_debate_session(integration_db_session: Session):
    debate_id = _create_debate_with_r1(integration_db_session)
    service = DebateService(integration_db_session)
    result = service.run_round_2(debate_id=debate_id, agents=_three_ok())
    integration_db_session.commit()
    assert isinstance(result, Round2Result)
    assert len(result.messages) == 3

    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded is not None
    assert isinstance(loaded.r2_messages, list)
    assert len(loaded.r2_messages) == 3
    persisted_agents = [d["agent"] for d in loaded.r2_messages]
    assert persisted_agents == ["conservative", "quality_of_life", "investments"]


def test_run_round_2_raises_when_r1_missing(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    integration_db_session.commit()
    service = DebateService(integration_db_session)
    with pytest.raises(ValueError):
        service.run_round_2(debate_id=debate.id, agents=_three_ok())


def test_run_round_2_raises_when_r1_empty(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    debate.r1_messages = []
    repo.save(debate)
    integration_db_session.commit()
    service = DebateService(integration_db_session)
    with pytest.raises(ValueError):
        service.run_round_2(debate_id=debate.id, agents=_three_ok())
