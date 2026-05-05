"""Debate test matrix — consolidates the 9 canonical scenarios from PRD §6.4.

Most scenarios delegate to existing tests (see `_matrix_coverage.md`). Only
gaps not covered elsewhere live as actual tests in this file. As of feature
72, the only gap was M7 (budget gate × debate cross-cut).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import delete

from polaris.config import get_settings
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.debate.domain.agent_message import AgentName
from polaris.debate.domain.services.round_1 import Round1Runner
from polaris.llm.budget import _reset_for_tests, get_budget_gate
from tests.integration.debate._factories import make_snapshot
from tests.integration.debate._fake_agent import make_fake_agent, make_message


@pytest.fixture(autouse=True)
def _reset_budget_singleton(monkeypatch):
    _reset_for_tests()
    yield
    _reset_for_tests()


def _clean_usage(session):
    session.execute(delete(LLMUsageModel))
    session.commit()


def test_M1_happy_path_r1_r2_no_r3():
    """Delegated — see tests/integration/debate/test_debate_graph.py::
    test_graph_happy_path_no_pause and ::test_graph_skips_r3_when_no_stance_change.
    """
    pytest.skip("covered by test_debate_graph.py (happy path + skip-R3)")


def test_M2_r3_triggers_on_stance_change_with_pending_refute():
    """Delegated — test_debate_graph.py::test_graph_runs_r3_when_triggered."""
    pytest.skip("covered by test_debate_graph.py and test_round_3.py")


def test_M3_need_info_aggregates_and_pauses():
    """Delegated — test_debate_service_pause_resume.py and test_debate_graph.py."""
    pytest.skip("covered by test_debate_service_pause_resume.py + test_debate_graph.py")


def test_M4_resume_after_simulated_restart():
    """Delegated — test_debate_graph.py::test_graph_resumes_after_user_answer_in_process
    + test_get_checkpointer_returns_singleton_for_same_path. Container restart is
    equivalent: checkpointer + SQLite preserve state across orchestrator instances.
    """
    pytest.skip("covered by test_debate_graph.py (in-process resume + checkpointer singleton)")


def test_M5_malformed_agent_message_is_dropped():
    """Delegated — multiple tests in test_round_1.py / test_round_2.py / test_round_3.py
    (invalid_message_becomes_failure_*, arbitrary_exception_becomes_failure_*) plus
    test_debate_graph.py::test_graph_completes_with_failed_agents_in_r1.
    """
    pytest.skip("covered by test_round_*.py and test_debate_graph.py")


def test_M6_timeouts_and_global_deadline():
    """Delegated — test_debate_timeouts.py (10 tests covering R1/R2/R3/formatter/global)."""
    pytest.skip("covered by test_debate_timeouts.py")


def test_M7_budget_exceeded_blocks_mid_debate(monkeypatch):
    """Cross-cut: when the budget gate is over-cap and Round1Runner invokes
    agents, BudgetExceededError fires inside agent.decide(). The runner
    catches it as Round1Failure(reason="exception") — debate degrades
    cleanly instead of leaking the budget error up to the user.

    Gap closed by feature 72 — no other test cuts across budget × debate.
    """
    monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "0.10")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()

    gate = get_budget_gate()
    # Stub the DB refresh: we want full control of the cached spend without
    # depending on a real DATA_DIR sqlite. After this, check_or_raise() reads
    # the value we set via record() rather than reloading from disk.
    monkeypatch.setattr(gate, "_refresh_from_db", lambda now: None)
    gate._loaded_at = datetime.now(timezone.utc)
    gate._month = datetime.now(timezone.utc).date().replace(day=1)
    gate.record(Decimal("0.50"))  # push spend over the 0.10 cap directly
    with pytest.raises(Exception) as preflight:
        gate.check_or_raise()
    assert "budget" in str(preflight.value).lower()

    def _budget_breaking_decide(snapshot_arg, visibility):
        gate.check_or_raise()  # raises BudgetExceededError
        return make_message(AgentName.conservative)

    agents = (
        make_fake_agent(agent_name=AgentName.conservative, behavior=_budget_breaking_decide),
        make_fake_agent(agent_name=AgentName.quality_of_life, behavior=_budget_breaking_decide),
        make_fake_agent(agent_name=AgentName.investments, behavior=_budget_breaking_decide),
    )
    runner = Round1Runner(agents=agents)
    snapshot = make_snapshot()
    result = runner.run(snapshot=snapshot, deadline_s=5.0)

    assert result.messages == ()
    assert len(result.failures) == 3
    assert all(f.reason == "exception" for f in result.failures)
    assert all("budget" in f.detail.lower() for f in result.failures)


def test_M8_poor_snapshot_carries_caveats_through():
    """Delegated — caveats path is decomposed:
    - tests/integration/debate/test_snapshot_builder.py covers caveat generation.
    - tests/unit/debate/test_deterministic_judge.py covers caveat propagation
      (the judge consumes snapshot.data_quality.caveats and merges them in the verdict).
    """
    pytest.skip("covered decomposed: test_snapshot_builder.py + test_deterministic_judge.py")


def test_M9_formatter_cannot_alter_recommendation():
    """Delegated — test_debate_formatter.py::test_format_does_not_mutate_verdict
    plus the validation_error / llm_exception fallbacks in the same file.
    """
    pytest.skip("covered by test_debate_formatter.py")
