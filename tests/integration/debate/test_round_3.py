from __future__ import annotations

import io
import time

import pytest
from loguru import logger
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from polaris.debate import (
    AgentMessageInvalidError,
    AgentMessageMapper,
    AgentName,
    DebateService,
    DebateSessionRepository,
    RespondsToRef,
    ResponseType,
    Round3Result,
    Round3Runner,
    Stance,
)
from tests.integration.debate._factories import make_snapshot
from tests.integration.debate._fake_agent import make_fake_agent, make_message


def _refute_to(target: AgentName) -> tuple[RespondsToRef, ...]:
    return (RespondsToRef(agent=target, argument_idx=0, type=ResponseType.refute),)


def _concede_to(target: AgentName) -> tuple[RespondsToRef, ...]:
    return (RespondsToRef(agent=target, argument_idx=0, type=ResponseType.concede),)


def _ok(agent: AgentName, **overrides):
    overrides.setdefault("round", 3)
    overrides.setdefault(
        "responds_to",
        _refute_to(
            AgentName.conservative if agent != AgentName.conservative else AgentName.quality_of_life
        ),
    )

    def _b(snapshot, visibility):
        return make_message(agent, **overrides)

    return _b


def _three_ok():
    return (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_ok(AgentName.conservative)),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _r1_unchanged():
    return (
        make_message(AgentName.conservative, round=1, stance=Stance.against),
        make_message(AgentName.quality_of_life, round=1, stance=Stance.favorable),
        make_message(AgentName.investments, round=1, stance=Stance.against),
    )


def _r2_no_trigger():
    # Same stances as r1, no change
    return (
        make_message(
            AgentName.conservative,
            round=2,
            stance=Stance.against,
            responds_to=_concede_to(AgentName.quality_of_life),
        ),
        make_message(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=_concede_to(AgentName.conservative),
        ),
        make_message(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=_concede_to(AgentName.quality_of_life),
        ),
    )


def _r2_trigger():
    # Conservative changes, QoL refutes Conservative
    return (
        make_message(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,
            responds_to=_concede_to(AgentName.quality_of_life),
        ),
        make_message(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=_refute_to(AgentName.conservative),
        ),
        make_message(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=_concede_to(AgentName.quality_of_life),
        ),
    )


def test_does_not_trigger_when_no_stance_change():
    snapshot = make_snapshot()
    agents = _three_ok()
    runner = Round3Runner(agents=agents)
    result = runner.run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_no_trigger()
    )
    assert result.triggered is False
    assert result.messages == ()
    assert result.failures == ()
    for a in agents:
        assert a.calls == []


def test_triggers_when_stance_changed_and_refute_targets_changer():
    snapshot = make_snapshot()
    agents = _three_ok()
    runner = Round3Runner(agents=agents)
    result = runner.run(snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger())
    assert result.triggered is True
    assert len(result.messages) == 3


def test_visibility_includes_r1_r2_and_r3_partial():
    snapshot = make_snapshot()
    r1 = _r1_unchanged()
    r2 = _r2_trigger()
    agents = _three_ok()
    by_name = {a.agent_name: a for a in agents}
    Round3Runner(agents=agents).run(snapshot=snapshot, r1_messages=r1, r2_messages=r2)
    for fake in agents:
        assert fake.calls[0].r1_messages == r1
        assert fake.calls[0].r2_messages == r2
        assert fake.calls[0].round == 3
    assert len(by_name[AgentName.conservative].calls[0].r2_partial_in_round) == 0
    assert len(by_name[AgentName.quality_of_life].calls[0].r2_partial_in_round) == 1
    assert len(by_name[AgentName.investments].calls[0].r2_partial_in_round) == 2


def test_runs_in_fixed_order_when_triggered():
    snapshot = make_snapshot()
    timestamps: dict[AgentName, float] = {}

    def _record(agent: AgentName):
        rt = _refute_to(
            AgentName.conservative if agent != AgentName.conservative else AgentName.quality_of_life
        )

        def _b(s, v):
            timestamps[agent] = time.perf_counter()
            time.sleep(0.05)
            return make_message(agent, round=3, responds_to=rt)

        return _b

    agents = (
        make_fake_agent(agent_name=AgentName.investments, behavior=_record(AgentName.investments)),
        make_fake_agent(
            agent_name=AgentName.conservative, behavior=_record(AgentName.conservative)
        ),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_record(AgentName.quality_of_life)
        ),
    )
    Round3Runner(agents=agents).run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger()
    )
    assert timestamps[AgentName.conservative] < timestamps[AgentName.quality_of_life]
    assert timestamps[AgentName.quality_of_life] < timestamps[AgentName.investments]


def test_runs_sequentially():
    snapshot = make_snapshot()

    def _slow(agent: AgentName):
        rt = _refute_to(
            AgentName.conservative if agent != AgentName.conservative else AgentName.quality_of_life
        )

        def _b(s, v):
            time.sleep(0.5)
            return make_message(agent, round=3, responds_to=rt)

        return _b

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_slow(AgentName.conservative)),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_slow(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_slow(AgentName.investments)),
    )
    start = time.perf_counter()
    Round3Runner(agents=agents).run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger()
    )
    elapsed = time.perf_counter() - start
    assert elapsed >= 1.4


def test_missing_responds_to_failure_in_r3(log_sink):
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(
            agent_name=AgentName.conservative,
            behavior=lambda s, v: make_message(AgentName.conservative, round=3, responds_to=()),
        ),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    result = Round3Runner(agents=agents).run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger()
    )
    assert any(f.reason == "missing_responds_to" for f in result.failures)
    assert "WARNING" in log_sink.getvalue()


def test_invalid_message_failure():
    snapshot = make_snapshot()

    def _raise(s, v):
        raise AgentMessageInvalidError(errors=[{"loc": "data_used", "msg": "empty"}])

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    result = Round3Runner(agents=agents).run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger()
    )
    assert any(f.reason == "invalid" for f in result.failures)


def test_arbitrary_exception_failure():
    snapshot = make_snapshot()

    def _raise(s, v):
        raise RuntimeError("kaboom")

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    result = Round3Runner(agents=agents).run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger()
    )
    assert any(f.reason == "exception" and "kaboom" in f.detail for f in result.failures)


def test_no_retry_on_failure():
    snapshot = make_snapshot()

    def _raise(s, v):
        raise AgentMessageInvalidError(errors=[{"loc": "x", "msg": "x"}])

    fake = make_fake_agent(agent_name=AgentName.conservative, behavior=_raise)
    others = (
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    Round3Runner(agents=(fake,) + others).run(
        snapshot=snapshot, r1_messages=_r1_unchanged(), r2_messages=_r2_trigger()
    )
    assert len(fake.calls) == 1


# ---- DebateService.run_round_3 ----


def _create_debate_with_r1_r2(session: Session, *, r2_triggers: bool) -> str:
    repo = DebateSessionRepository(session)
    snapshot = make_snapshot()
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=snapshot)
    debate.r1_messages = [AgentMessageMapper.to_json(m) for m in _r1_unchanged()]
    r2 = _r2_trigger() if r2_triggers else _r2_no_trigger()
    debate.r2_messages = [AgentMessageMapper.to_json(m) for m in r2]
    repo.save(debate)
    session.commit()
    return debate.id


def test_run_round_3_persists_to_debate_session_when_triggered(integration_db_session: Session):
    debate_id = _create_debate_with_r1_r2(integration_db_session, r2_triggers=True)
    service = DebateService(integration_db_session)
    result = service.run_round_3(debate_id=debate_id, agents=_three_ok())
    integration_db_session.commit()
    assert isinstance(result, Round3Result)
    assert result.triggered is True
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded is not None
    assert isinstance(loaded.r3_messages, list)
    assert len(loaded.r3_messages) == 3


def test_run_round_3_persists_empty_list_when_not_triggered(integration_db_session: Session):
    debate_id = _create_debate_with_r1_r2(integration_db_session, r2_triggers=False)
    service = DebateService(integration_db_session)
    result = service.run_round_3(debate_id=debate_id, agents=_three_ok())
    integration_db_session.commit()
    assert result.triggered is False
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded is not None
    assert loaded.r3_messages == []


def test_run_round_3_raises_when_r1_or_r2_missing(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    integration_db_session.commit()
    service = DebateService(integration_db_session)
    with pytest.raises(ValueError):
        service.run_round_3(debate_id=debate.id, agents=_three_ok())


def test_debate_session_round_trip_with_r3_messages(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    debate.r3_messages = [
        AgentMessageMapper.to_json(
            make_message(
                AgentName.conservative,
                round=3,
                responds_to=_refute_to(AgentName.quality_of_life),
            )
        )
    ]
    repo.save(debate)
    integration_db_session.commit()
    loaded = repo.load(debate.id)
    assert loaded is not None
    assert isinstance(loaded.r3_messages, list)
    assert len(loaded.r3_messages) == 1


def test_debate_session_round_trip_with_r3_messages_none(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    integration_db_session.commit()
    loaded = repo.load(debate.id)
    assert loaded is not None
    assert loaded.r3_messages is None


def test_migration_0007_adds_r3_messages_column(integration_db_session: Session):
    bind = integration_db_session.get_bind()
    cols = {c["name"] for c in inspect(bind).get_columns("debate_session")}
    assert "r3_messages" in cols
