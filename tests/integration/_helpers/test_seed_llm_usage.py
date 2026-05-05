from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete, select

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from tests._helpers.llm_usage import seed_llm_usage


def _clean(session):
    session.execute(delete(LLMUsageModel))
    session.commit()


def test_seed_llm_usage_inserts_row_with_defaults(integration_db_session):
    _clean(integration_db_session)
    row = seed_llm_usage(integration_db_session, role="orchestrator", cost=Decimal("0.05"))
    rows = integration_db_session.execute(select(LLMUsageModel)).scalars().all()
    assert len(rows) == 1
    assert rows[0].function_role == "orchestrator"
    assert rows[0].cost_estimate == Decimal("0.05")
    assert rows[0].error is None
    assert row.id == rows[0].id


def test_seed_llm_usage_accepts_error(integration_db_session):
    _clean(integration_db_session)
    seed_llm_usage(integration_db_session, role="parser_invoice", error="boom")
    rows = integration_db_session.execute(select(LLMUsageModel)).scalars().all()
    assert len(rows) == 1
    assert rows[0].error == "boom"


def test_seed_llm_usage_uses_now_when_ts_omitted(integration_db_session):
    _clean(integration_db_session)
    before = datetime.now(timezone.utc)
    seed_llm_usage(integration_db_session, role="r")
    after = datetime.now(timezone.utc)
    rows = integration_db_session.execute(select(LLMUsageModel)).scalars().all()
    ts = rows[0].timestamp
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    assert before - timedelta(seconds=5) <= ts <= after + timedelta(seconds=5)


def test_seed_llm_usage_respects_explicit_ts(integration_db_session):
    _clean(integration_db_session)
    explicit = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
    seed_llm_usage(integration_db_session, role="r", ts=explicit)
    rows = integration_db_session.execute(select(LLMUsageModel)).scalars().all()
    ts = rows[0].timestamp
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    assert ts == explicit


def test_seed_llm_usage_provider_default_is_anthropic(integration_db_session):
    _clean(integration_db_session)
    seed_llm_usage(integration_db_session, role="r")
    rows = integration_db_session.execute(select(LLMUsageModel)).scalars().all()
    assert rows[0].provider == LLMProvider.anthropic
