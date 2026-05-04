from __future__ import annotations

import io
import time
from datetime import date
from decimal import Decimal

import pytest
from loguru import logger
from sqlalchemy.orm import Session

from polaris.debate import (
    AgentMessageInvalidError,
    AgentName,
    DebateService,
    DebateSessionRepository,
    DecisionRequest,
    Round1ConfigError,
    Round1Result,
    Round1Runner,
)
from tests.integration.debate._factories import make_snapshot
from tests.integration.debate._fake_agent import make_fake_agent, make_message


def _ok(agent: AgentName, **overrides):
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
        return make_message(agent)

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


def test_runs_three_agents_in_parallel():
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
    runner = Round1Runner(agents=agents)
    start = time.perf_counter()
    result = runner.run(snapshot=snapshot)
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0, f"expected parallel < 1.0s, got {elapsed:.2f}s"
    assert len(result.messages) == 3


def test_returns_messages_in_alphabetical_agent_order():
    snapshot = make_snapshot()
    agents = _three_ok()
    runner = Round1Runner(agents=(agents[1], agents[2], agents[0]))  # any order
    result = runner.run(snapshot=snapshot)
    assert [m.agent for m in result.messages] == [
        AgentName.conservative,
        AgentName.investments,
        AgentName.quality_of_life,
    ]


def test_invalid_message_becomes_failure_not_propagated(log_sink):
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_invalid()),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    runner = Round1Runner(agents=agents)
    result = runner.run(snapshot=snapshot)
    assert len(result.messages) == 2
    assert len(result.failures) == 1
    assert result.failures[0].agent is AgentName.conservative
    assert result.failures[0].reason == "invalid"
    assert "WARNING" in log_sink.getvalue()
    assert "conservative" in log_sink.getvalue()


def test_arbitrary_exception_becomes_failure_not_propagated(log_sink):
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_runtime("kaboom")),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    runner = Round1Runner(agents=agents)
    result = runner.run(snapshot=snapshot)
    assert len(result.messages) == 2
    assert len(result.failures) == 1
    assert result.failures[0].reason == "exception"
    assert "kaboom" in result.failures[0].detail


def test_all_three_failing_returns_empty_messages_with_three_failures():
    snapshot = make_snapshot()
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_runtime()),
        make_fake_agent(agent_name=AgentName.quality_of_life, behavior=_raise_invalid()),
        make_fake_agent(agent_name=AgentName.investments, behavior=_raise_runtime()),
    )
    runner = Round1Runner(agents=agents)
    result = runner.run(snapshot=snapshot)
    assert result.messages == ()
    assert len(result.failures) == 3


def test_visibility_is_round_1_with_no_prior_messages():
    snapshot = make_snapshot()
    agents = _three_ok()
    runner = Round1Runner(agents=agents)
    runner.run(snapshot=snapshot)
    for fake in agents:
        assert len(fake.calls) == 1
        v = fake.calls[0]
        assert v.round == 1
        assert v.r1_messages == ()
        assert v.r2_messages == ()
        assert v.r2_partial_in_round == ()


def test_config_error_when_wrong_agent_count():
    a, b, _ = _three_ok()
    with pytest.raises(Round1ConfigError):
        Round1Runner(agents=(a, b))


def test_config_error_on_duplicate_agents():
    a = make_fake_agent(agent_name=AgentName.conservative, behavior=_ok(AgentName.conservative))
    b = make_fake_agent(agent_name=AgentName.conservative, behavior=_ok(AgentName.conservative))
    c = make_fake_agent(
        agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
    )
    with pytest.raises(Round1ConfigError):
        Round1Runner(agents=(a, b, c))


def test_no_retry_on_invalid():
    snapshot = make_snapshot()
    fake = make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_invalid())
    others = (
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    Round1Runner(agents=(fake,) + others).run(snapshot=snapshot)
    assert len(fake.calls) == 1


# ---- DebateService.run_round_1 ----


def _decision_request():
    return DecisionRequest(
        description="Notebook Dell XPS",
        total_value=Decimal("8000.00"),
        installments=12,
        installment_value=Decimal("666.67"),
        intended_date=date(2026, 5, 15),
        user_intent="upgrade work machine",
    )


def _create_debate(session: Session) -> str:
    repo = DebateSessionRepository(session)
    snapshot = make_snapshot()
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=snapshot)
    session.commit()
    return debate.id


def test_run_round_1_persists_to_debate_session(integration_db_session: Session):
    debate_id = _create_debate(integration_db_session)
    agents = _three_ok()
    service = DebateService(integration_db_session)
    result = service.run_round_1(debate_id=debate_id, agents=agents)
    integration_db_session.commit()
    assert isinstance(result, Round1Result)
    assert len(result.messages) == 3

    repo = DebateSessionRepository(integration_db_session)
    loaded = repo.load(debate_id)
    assert loaded is not None
    assert isinstance(loaded.r1_messages, list)
    assert len(loaded.r1_messages) == 3
    persisted_agents = sorted(d["agent"] for d in loaded.r1_messages)
    assert persisted_agents == ["conservative", "investments", "quality_of_life"]
    for d in loaded.r1_messages:
        assert d["round"] == 1


def test_run_round_1_persists_empty_when_all_fail(integration_db_session: Session):
    debate_id = _create_debate(integration_db_session)
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_raise_runtime()),
        make_fake_agent(agent_name=AgentName.quality_of_life, behavior=_raise_invalid()),
        make_fake_agent(agent_name=AgentName.investments, behavior=_raise_runtime()),
    )
    service = DebateService(integration_db_session)
    service.run_round_1(debate_id=debate_id, agents=agents)
    integration_db_session.commit()
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded is not None
    assert loaded.r1_messages == []


def test_run_round_1_does_not_commit(integration_db_session: Session, monkeypatch):
    debate_id = _create_debate(integration_db_session)
    agents = _three_ok()
    service = DebateService(integration_db_session)
    commit_calls = {"n": 0}
    original_commit = integration_db_session.commit

    def _spy_commit():
        commit_calls["n"] += 1
        return original_commit()

    monkeypatch.setattr(integration_db_session, "commit", _spy_commit)
    service.run_round_1(debate_id=debate_id, agents=agents)
    assert commit_calls["n"] == 0


def test_run_round_1_raises_when_debate_not_found(integration_db_session: Session):
    service = DebateService(integration_db_session)
    agents = _three_ok()
    with pytest.raises(ValueError):
        service.run_round_1(debate_id="00000000-0000-0000-0000-000000000000", agents=agents)
