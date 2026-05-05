from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.llm.usage_stats import recent_errors


@pytest.fixture(autouse=True)
def _clean_usage(integration_db_session):
    integration_db_session.execute(delete(LLMUsageModel))
    integration_db_session.commit()
    yield
    integration_db_session.execute(delete(LLMUsageModel))
    integration_db_session.commit()


def _seed(
    session,
    *,
    role: str = "orchestrator",
    error: str | None = None,
    ts: datetime | None = None,
    provider: LLMProvider = LLMProvider.anthropic,
    model: str = "claude-sonnet-4-6",
):
    when = ts or datetime.now(timezone.utc)
    session.add(
        LLMUsageModel(
            timestamp=when,
            function_role=role,
            provider=provider,
            model=model,
            input_tokens=10,
            output_tokens=20,
            latency_ms=100,
            cost_estimate=0,
            error=error,
        )
    )
    session.commit()


def test_recent_errors_returns_only_failures(integration_db_session):
    _seed(integration_db_session)
    _seed(integration_db_session)
    _seed(integration_db_session)
    _seed(integration_db_session, error="timeout")
    _seed(integration_db_session, error="schema invalid")
    rows = recent_errors(integration_db_session)
    assert len(rows) == 2
    assert all(r["error"] for r in rows)


def test_recent_errors_orders_desc_by_timestamp(integration_db_session):
    now = datetime.now(timezone.utc)
    _seed(integration_db_session, error="older", ts=now - timedelta(hours=2))
    _seed(integration_db_session, error="newer", ts=now - timedelta(hours=1))
    rows = recent_errors(integration_db_session)
    assert [r["error"] for r in rows] == ["newer", "older"]


def test_recent_errors_truncates_long_error_msg(integration_db_session):
    long_err = "x" * 500
    _seed(integration_db_session, error=long_err)
    rows = recent_errors(integration_db_session)
    assert len(rows) == 1
    assert rows[0]["error"].endswith("...")
    assert len(rows[0]["error"]) == 203  # 200 chars + "..."


def test_recent_errors_does_not_truncate_short_msg(integration_db_session):
    _seed(integration_db_session, error="short")
    rows = recent_errors(integration_db_session)
    assert rows[0]["error"] == "short"


def test_recent_errors_filters_by_month(integration_db_session):
    now = datetime.now(timezone.utc)
    current_month = now.replace(day=15)
    last_month_anchor = (now.replace(day=1) - timedelta(days=1)).replace(day=15)
    _seed(integration_db_session, error="this-month", ts=current_month)
    _seed(integration_db_session, error="last-month", ts=last_month_anchor)
    ref = f"{current_month.year:04d}-{current_month.month:02d}"
    rows = recent_errors(integration_db_session, reference_month=ref)
    assert len(rows) == 1
    assert rows[0]["error"] == "this-month"


def test_recent_errors_empty_returns_empty_list(integration_db_session):
    assert recent_errors(integration_db_session) == []


def test_recent_errors_respects_limit(integration_db_session):
    now = datetime.now(timezone.utc)
    for i in range(5):
        _seed(integration_db_session, error=f"err{i}", ts=now - timedelta(minutes=i))
    rows = recent_errors(integration_db_session, limit=2)
    assert len(rows) == 2
    assert rows[0]["error"] == "err0"
    assert rows[1]["error"] == "err1"


def test_recent_errors_payload_shape(integration_db_session):
    _seed(integration_db_session, error="boom", role="parser_invoice", model="gpt-4o-mini")
    rows = recent_errors(integration_db_session)
    assert set(rows[0].keys()) >= {"timestamp", "function_role", "provider", "model", "error"}
    assert rows[0]["function_role"] == "parser_invoice"
    assert rows[0]["model"] == "gpt-4o-mini"
    assert rows[0]["provider"] == "anthropic"
    assert "T" in rows[0]["timestamp"]  # ISO 8601 contains 'T'
