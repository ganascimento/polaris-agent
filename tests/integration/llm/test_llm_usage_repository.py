from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

from sqlalchemy import select

from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_usage import LLMUsageModel
from polaris.infra.llm import LLMUsageMapper, LLMUsageRecord, LLMUsageRepository


def _record(error: str | None = None) -> LLMUsageRecord:
    return LLMUsageRecord(
        timestamp=datetime.now(UTC),
        function_role="orchestrator",
        provider=LLMProvider.anthropic,
        model="claude-sonnet-4-6",
        input_tokens=100,
        output_tokens=50,
        latency_ms=1234,
        cost_estimate=Decimal("0.001050"),
        error=error,
    )


def test_record_persists_all_fields(integration_db_session):
    rec = _record()
    LLMUsageRepository(integration_db_session).record(rec)
    integration_db_session.commit()

    row = integration_db_session.execute(
        select(LLMUsageModel).where(LLMUsageModel.id == rec.id)
    ).scalar_one()
    assert row.function_role == "orchestrator"
    assert row.provider == LLMProvider.anthropic
    assert row.model == "claude-sonnet-4-6"
    assert row.input_tokens == 100
    assert row.output_tokens == 50
    assert row.latency_ms == 1234
    assert row.cost_estimate == Decimal("0.001050")
    assert row.error is None


def test_record_with_error_field(integration_db_session):
    rec = _record(error="rate limit hit")
    LLMUsageRepository(integration_db_session).record(rec)
    integration_db_session.commit()

    row = integration_db_session.execute(
        select(LLMUsageModel).where(LLMUsageModel.id == rec.id)
    ).scalar_one()
    assert row.error == "rate limit hit"


def test_record_with_null_error(integration_db_session):
    rec = _record(error=None)
    LLMUsageRepository(integration_db_session).record(rec)
    integration_db_session.commit()

    row = integration_db_session.execute(
        select(LLMUsageModel).where(LLMUsageModel.id == rec.id)
    ).scalar_one()
    assert row.error is None


def test_record_does_not_commit_caller_session(integration_db_session, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr(integration_db_session, "commit", spy)
    LLMUsageRepository(integration_db_session).record(_record())
    assert spy.call_count == 0


def test_record_returns_none(integration_db_session):
    assert LLMUsageRepository(integration_db_session).record(_record()) is None


def test_repository_returns_entity_via_separate_query(integration_db_session):
    rec = _record()
    LLMUsageRepository(integration_db_session).record(rec)
    integration_db_session.commit()
    row = integration_db_session.execute(
        select(LLMUsageModel).where(LLMUsageModel.id == rec.id)
    ).scalar_one()
    entity = LLMUsageMapper.to_entity(row)
    assert isinstance(entity, LLMUsageRecord)
    assert entity.function_role == "orchestrator"
