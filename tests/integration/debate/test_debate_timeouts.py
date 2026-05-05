from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from polaris.config import get_settings
from polaris.db.enums import DebateStatus
from polaris.debate import (
    AgentName,
    Confidence,
    DebateFormatter,
    DebateOrchestrator,
    DebateSessionRepository,
    DebateTimeouts,
    RespondsToRef,
    ResponseType,
    Round1Runner,
    Round2Runner,
    Round3Runner,
    Stance,
    TimeBudgetExceededError,
    Verdict,
    get_checkpointer,
    get_default_timeouts,
)
from polaris.debate.formatter.schema import FormattedResponse
from polaris.debate.graph.checkpointer import _clear_singleton_for_test
from tests.integration.debate._factories import make_snapshot
from tests.integration.debate._fake_agent import make_fake_agent, make_message


@pytest.fixture()
def graph_db() -> Iterator[tuple[str, sessionmaker]]:
    os.environ.setdefault("TELEGRAM_BOT_TOKEN", "fake")
    os.environ.setdefault("LLM_API_KEY", "fake")
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    url = f"sqlite:///{tmp.name}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    engine = create_engine(url, future=True, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
    _clear_singleton_for_test()
    try:
        yield tmp.name, factory
    finally:
        engine.dispose()
        _clear_singleton_for_test()
        os.unlink(tmp.name)


def _make_session_factory(factory: sessionmaker):
    @contextmanager
    def _f():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    return _f


def _create_debate(factory: sessionmaker) -> str:
    sf = _make_session_factory(factory)
    with sf() as session:
        repo = DebateSessionRepository(session)
        debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
        session.commit()
        return debate.id


# ---- Settings ----


def test_settings_loaded_from_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DEBATE_GLOBAL_DEADLINE_S", "10.0")
    get_settings.cache_clear()
    s = get_settings()
    assert s.debate_global_deadline_s == 10.0
    get_settings.cache_clear()


def test_get_default_timeouts_uses_settings(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DEBATE_R1_TIMEOUT_S", "7.5")
    get_settings.cache_clear()
    t = get_default_timeouts()
    assert t.r1_total_s == 7.5
    get_settings.cache_clear()


# ---- Per-call runner timeouts ----


def test_round_1_timeout_becomes_failure():
    snapshot = make_snapshot()

    def _slow(s, v):
        time.sleep(0.5)
        return make_message(AgentName.conservative)

    fake_slow = make_fake_agent(agent_name=AgentName.conservative, behavior=_slow)
    fake_q = make_fake_agent(
        agent_name=AgentName.quality_of_life,
        behavior=lambda s, v: make_message(AgentName.quality_of_life),
    )
    fake_i = make_fake_agent(
        agent_name=AgentName.investments,
        behavior=lambda s, v: make_message(AgentName.investments),
    )
    runner = Round1Runner(agents=(fake_slow, fake_q, fake_i))
    start = time.perf_counter()
    result = runner.run(snapshot=snapshot, deadline_s=0.1)
    elapsed = time.perf_counter() - start
    assert any(f.reason == "timeout" for f in result.failures)
    assert elapsed < 0.4


def test_round_1_timeout_does_not_retry():
    def _slow(s, v):
        time.sleep(0.3)
        return make_message(AgentName.conservative)

    fake_slow = make_fake_agent(agent_name=AgentName.conservative, behavior=_slow)
    fake_q = make_fake_agent(
        agent_name=AgentName.quality_of_life,
        behavior=lambda s, v: make_message(AgentName.quality_of_life),
    )
    fake_i = make_fake_agent(
        agent_name=AgentName.investments,
        behavior=lambda s, v: make_message(AgentName.investments),
    )
    Round1Runner(agents=(fake_slow, fake_q, fake_i)).run(snapshot=make_snapshot(), deadline_s=0.1)
    assert len(fake_slow.calls) == 1


def _r1_msgs():
    return (
        make_message(AgentName.conservative, round=1, stance=Stance.against),
        make_message(AgentName.quality_of_life, round=1, stance=Stance.favorable),
        make_message(AgentName.investments, round=1, stance=Stance.against),
    )


def test_round_2_timeout_does_not_block_next_agent():
    rt = (RespondsToRef(agent=AgentName.conservative, argument_idx=0, type=ResponseType.refute),)

    def _slow_cons(s, v):
        time.sleep(0.5)
        return make_message(AgentName.conservative, round=2, responds_to=rt)

    def _ok(agent):
        def _b(s, v):
            return make_message(agent, round=2, responds_to=rt)

        return _b

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_slow_cons),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    start = time.perf_counter()
    result = Round2Runner(agents=agents).run(
        snapshot=make_snapshot(), r1_messages=_r1_msgs(), deadline_s=0.1
    )
    elapsed = time.perf_counter() - start
    assert any(f.reason == "timeout" and f.agent is AgentName.conservative for f in result.failures)
    assert len(result.messages) == 2  # qol + inv still ran
    assert elapsed < 0.4


def test_round_3_timeout_does_not_block_next_agent():
    rt = (RespondsToRef(agent=AgentName.conservative, argument_idx=0, type=ResponseType.refute),)

    def _slow_cons(s, v):
        time.sleep(0.5)
        return make_message(AgentName.conservative, round=3, responds_to=rt)

    def _ok(agent):
        def _b(s, v):
            return make_message(agent, round=3, responds_to=rt)

        return _b

    # Build r1/r2 that triggers R3 (stance change + refute)
    r1 = _r1_msgs()
    r2 = (
        make_message(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
        make_message(
            AgentName.quality_of_life,
            round=2,
            stance=Stance.favorable,
            responds_to=(RespondsToRef(AgentName.conservative, 0, ResponseType.refute),),
        ),
        make_message(
            AgentName.investments,
            round=2,
            stance=Stance.against,
            responds_to=(RespondsToRef(AgentName.quality_of_life, 0, ResponseType.concede),),
        ),
    )
    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_slow_cons),
        make_fake_agent(
            agent_name=AgentName.quality_of_life, behavior=_ok(AgentName.quality_of_life)
        ),
        make_fake_agent(agent_name=AgentName.investments, behavior=_ok(AgentName.investments)),
    )
    start = time.perf_counter()
    result = Round3Runner(agents=agents).run(
        snapshot=make_snapshot(), r1_messages=r1, r2_messages=r2, deadline_s=0.1
    )
    elapsed = time.perf_counter() - start
    assert any(f.reason == "timeout" for f in result.failures)
    assert len(result.messages) == 2
    assert elapsed < 0.4


# ---- Formatter timeout ----


def _make_verdict():
    from decimal import Decimal

    from polaris.debate.domain.services.judge import Recommendation, WeightApplied

    return Verdict(
        recommendation=Recommendation.proceed,
        confidence=Confidence.medium,
        rationale="x",
        arguments_by_agent={AgentName.conservative: ("a",)},
        data_cited=("current_balance",),
        weights_applied=(
            WeightApplied(agent=AgentName.conservative, weight=Decimal("1"), reason="baseline"),
        ),
        caveats=(),
    )


def test_formatter_timeout_falls_back():
    chat = MagicMock()
    factory = MagicMock(return_value=chat)

    def _slow(*_a, **_kw):
        time.sleep(0.5)
        return FormattedResponse(text="never")

    with patch("polaris.debate.formatter.service.structured_output", side_effect=_slow):
        start = time.perf_counter()
        result = DebateFormatter(llm_factory=factory, locale="pt-BR").format(
            _make_verdict(), deadline_s=0.1
        )
        elapsed = time.perf_counter() - start
    assert "prosseguir" in result.lower() or "recomendaria" in result.lower()
    assert elapsed < 0.4


# ---- Orchestrator ----


def _ok_agent(agent: AgentName):
    target = (
        AgentName.conservative if agent != AgentName.conservative else AgentName.quality_of_life
    )
    rt = (RespondsToRef(agent=target, argument_idx=0, type=ResponseType.refute),)

    def _b(s, v):
        return make_message(
            agent,
            round=v.round,
            stance=Stance.favorable,
            responds_to=(rt if v.round >= 2 else ()),
        )

    return make_fake_agent(agent_name=agent, behavior=_b)


def test_orchestrator_completes_within_deadline(graph_db):
    db_path, factory = graph_db
    debate_id = _create_debate(factory)
    sf = _make_session_factory(factory)
    cp = get_checkpointer(db_path)
    agents = (
        _ok_agent(AgentName.conservative),
        _ok_agent(AgentName.quality_of_life),
        _ok_agent(AgentName.investments),
    )
    orch = DebateOrchestrator(
        session_factory=sf,
        agents=agents,
        judge_fn=lambda state: {"recommendation": "proceed"},
        formatter_fn=lambda state: "ok",
        timeouts=DebateTimeouts(
            global_deadline_s=10.0,
            r1_total_s=2.0,
            r2_per_agent_s=2.0,
            r3_per_agent_s=2.0,
            formatter_s=2.0,
        ),
        checkpointer=cp,
    )
    final = orch.run_decision_with_timeout(debate_id=debate_id)
    assert final["status"] == "completed"


def test_orchestrator_passes_configured_node_timeouts(graph_db):
    db_path, factory = graph_db
    debate_id = _create_debate(factory)
    sf = _make_session_factory(factory)
    cp = get_checkpointer(db_path)
    agents = (
        _ok_agent(AgentName.conservative),
        _ok_agent(AgentName.quality_of_life),
        _ok_agent(AgentName.investments),
    )
    seen_formatter_deadlines = []

    def _formatter(state, *, deadline_s):
        seen_formatter_deadlines.append(deadline_s)
        return "ok"

    orch = DebateOrchestrator(
        session_factory=sf,
        agents=agents,
        judge_fn=lambda state: {"recommendation": "proceed"},
        formatter_fn=_formatter,
        timeouts=DebateTimeouts(
            global_deadline_s=10.0,
            r1_total_s=1.1,
            r2_per_agent_s=1.2,
            r3_per_agent_s=1.3,
            formatter_s=1.4,
        ),
        checkpointer=cp,
    )
    final = orch.run_decision_with_timeout(debate_id=debate_id)
    assert final["status"] == "completed"
    assert all(agent.deadlines[0] == 1.1 for agent in agents)
    assert all(1.2 in agent.deadlines for agent in agents)
    assert seen_formatter_deadlines == [1.4]


def test_orchestrator_times_out_and_marks_abandoned(graph_db):
    db_path, factory = graph_db
    debate_id = _create_debate(factory)
    sf = _make_session_factory(factory)
    cp = get_checkpointer(db_path)

    def _very_slow(s, v):
        time.sleep(2.0)
        return make_message(AgentName.conservative)

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_very_slow),
        _ok_agent(AgentName.quality_of_life),
        _ok_agent(AgentName.investments),
    )
    orch = DebateOrchestrator(
        session_factory=sf,
        agents=agents,
        judge_fn=lambda state: {"recommendation": "proceed"},
        formatter_fn=lambda state: "ok",
        timeouts=DebateTimeouts(
            global_deadline_s=0.3,
            r1_total_s=10.0,
            r2_per_agent_s=10.0,
            r3_per_agent_s=10.0,
            formatter_s=10.0,
        ),
        checkpointer=cp,
    )
    with pytest.raises(TimeBudgetExceededError):
        orch.run_decision_with_timeout(debate_id=debate_id)

    with sf() as session:
        loaded = DebateSessionRepository(session).load(debate_id)
    assert loaded.status == DebateStatus.abandoned
