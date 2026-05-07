from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from polaris.infra.config import get_settings
from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_usage import LLMUsageModel
from polaris.infra.llm.budget import BudgetExceededError, BudgetGate, _reset_for_tests


@pytest.fixture(autouse=True)
def _reset_singleton():
    _reset_for_tests()
    yield
    _reset_for_tests()


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def patch_session(monkeypatch, integration_db_engine):
    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    with Session(bind=integration_db_engine) as cleanup:
        cleanup.execute(delete(LLMUsageModel))
        cleanup.commit()

    @contextmanager
    def fake_get_session():
        session = Session(bind=integration_db_engine)
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr("polaris.infra.llm.budget.get_session", fake_get_session)
    yield integration_db_engine

    with Session(bind=integration_db_engine) as cleanup:
        cleanup.execute(delete(LLMUsageModel))
        cleanup.commit()


def _now() -> datetime:
    return datetime.now(UTC)


def _add_usage(session, cost: Decimal, when: datetime | None = None) -> None:
    row = LLMUsageModel(
        function_role="t",
        provider=LLMProvider.anthropic,
        model="claude-sonnet-4-6",
        input_tokens=0,
        output_tokens=0,
        latency_ms=0,
        cost_estimate=cost,
        timestamp=when or _now(),
    )
    session.add(row)
    session.flush()


def test_refresh_from_db_sums_current_month(patch_session):
    from sqlalchemy.orm import Session

    last_month = _now().replace(day=1) - timedelta(days=1)
    with Session(bind=patch_session) as s:
        _add_usage(s, Decimal("0.10"))
        _add_usage(s, Decimal("0.20"))
        _add_usage(s, Decimal("0.30"))
        _add_usage(s, Decimal("100.00"), when=last_month)
        _add_usage(s, Decimal("100.00"), when=last_month)
        s.commit()

    gate = BudgetGate()
    gate._refresh_if_stale()
    assert gate._spend == Decimal("0.60")


def test_refresh_empty_table(patch_session):
    gate = BudgetGate()
    gate._refresh_if_stale()
    assert gate._spend == Decimal("0")


def test_check_or_raise_blocks_after_db_over_budget(patch_session, monkeypatch):
    from sqlalchemy.orm import Session

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("LLM_MONTHLY_BUDGET_USD", "5")
    get_settings.cache_clear()

    with Session(bind=patch_session) as s:
        _add_usage(s, Decimal("5.01"))
        s.commit()

    gate = BudgetGate()
    with pytest.raises(BudgetExceededError):
        gate.check_or_raise()
