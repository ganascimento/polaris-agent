import io
import time
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from langchain_core.outputs import Generation, LLMResult
from loguru import logger
from sqlalchemy import func, select

from polaris.infra.db.enums import LLMProvider
from polaris.infra.db.models.llm_usage import LLMUsageModel
from polaris.infra.llm.usage_callback import UsageCallbackHandler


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

    monkeypatch.setattr("polaris.infra.llm.usage_callback.get_session", fake_get_session)
    yield integration_db_engine

    with Session(bind=integration_db_engine) as cleanup:
        cleanup.execute(delete(LLMUsageModel))
        cleanup.commit()


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _meta(role: str = "orchestrator") -> dict:
    return {
        "function_role": role,
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
    }


def _llm_result(prompt_tokens: int = 100, completion_tokens: int = 50) -> LLMResult:
    return LLMResult(
        generations=[[Generation(text="hi")]],
        llm_output={
            "token_usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}
        },
    )


def _count_rows(engine) -> int:
    from sqlalchemy.orm import Session

    with Session(bind=engine) as s:
        return s.scalar(select(func.count()).select_from(LLMUsageModel))


def test_on_llm_end_persists_success_record(patch_session):
    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata=_meta())
    time.sleep(0.005)
    handler.on_llm_end(_llm_result(), run_id=rid, metadata=_meta())
    assert _count_rows(patch_session) == 1


def test_on_llm_error_persists_error_record(patch_session):
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata=_meta())
    handler.on_llm_error(RuntimeError("rate limit"), run_id=rid, metadata=_meta())

    with Session(bind=patch_session) as s:
        rows = s.execute(select(LLMUsageModel)).scalars().all()
    assert len(rows) == 1
    assert "rate limit" in (rows[0].error or "")
    assert rows[0].input_tokens == 0
    assert rows[0].output_tokens == 0


def test_callback_uses_cost_estimate(patch_session, monkeypatch):
    spy = MagicMock(return_value=Decimal("0.999"))
    monkeypatch.setattr("polaris.infra.llm.usage_callback.cost_estimate", spy)

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata=_meta())
    handler.on_llm_end(_llm_result(), run_id=rid, metadata=_meta())

    spy.assert_called_once()
    args = spy.call_args.args
    assert args[0] == LLMProvider.anthropic
    assert args[1] == "claude-sonnet-4-6"
    assert args[2] == 100
    assert args[3] == 50

    from sqlalchemy.orm import Session

    with Session(bind=patch_session) as s:
        row = s.execute(select(LLMUsageModel)).scalar_one()
    assert row.cost_estimate == Decimal("0.999000")


def test_callback_missing_provider_metadata_skips_record(patch_session, log_sink):
    """Missing provider/model in metadata: skip record to avoid miscategorizing cost."""
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata={})
    handler.on_llm_end(_llm_result(), run_id=rid, metadata={})

    with Session(bind=patch_session) as s:
        rows = s.execute(select(LLMUsageModel)).scalars().all()
    assert rows == []
    assert "missing provider/model metadata" in log_sink.getvalue()


def test_callback_missing_function_role_logs_unknown_role(patch_session, log_sink):
    """function_role missing but provider/model present: record with role='unknown'."""
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    md = {"provider": "anthropic", "model": "claude-sonnet-4-6"}
    handler.on_llm_start({}, [], run_id=rid, metadata=md)
    handler.on_llm_end(_llm_result(), run_id=rid, metadata=md)

    with Session(bind=patch_session) as s:
        row = s.execute(select(LLMUsageModel)).scalar_one()
    assert row.function_role == "unknown"
    assert "missing function_role" in log_sink.getvalue()


def test_callback_unknown_provider_skips_record(patch_session, log_sink):
    """Unknown provider string: skip rather than silently fall back to openai."""
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    md = {"function_role": "x", "provider": "future-provider", "model": "m"}
    handler.on_llm_start({}, [], run_id=rid, metadata=md)
    handler.on_llm_end(_llm_result(), run_id=rid, metadata=md)

    with Session(bind=patch_session) as s:
        rows = s.execute(select(LLMUsageModel)).scalars().all()
    assert rows == []
    assert "unknown provider" in log_sink.getvalue()


def test_callback_missing_token_usage_uses_zero(patch_session):
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata=_meta())
    empty = LLMResult(generations=[[Generation(text="x")]], llm_output=None)
    handler.on_llm_end(empty, run_id=rid, metadata=_meta())

    with Session(bind=patch_session) as s:
        row = s.execute(select(LLMUsageModel)).scalar_one()
    assert row.input_tokens == 0
    assert row.output_tokens == 0


def test_callback_persist_failure_does_not_raise(monkeypatch, log_sink):
    @contextmanager
    def broken_session():
        raise RuntimeError("db down")

    monkeypatch.setattr("polaris.infra.llm.usage_callback.get_session", broken_session)

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata=_meta())
    handler.on_llm_end(_llm_result(), run_id=rid, metadata=_meta())  # should not raise
    assert "failed to persist llm_usage" in log_sink.getvalue()


def test_on_llm_end_reuses_metadata_captured_at_start(patch_session):
    """LangChain only passes `metadata` to on_*_start, not on_llm_end.
    Regression: end hook must reuse what start stored, otherwise every
    record is dropped (silent zero in `polaris stats`).
    """
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_llm_start({}, [], run_id=rid, metadata=_meta())
    handler.on_llm_end(_llm_result(), run_id=rid)  # no metadata kwarg

    with Session(bind=patch_session) as s:
        rows = s.execute(select(LLMUsageModel)).scalars().all()
    assert len(rows) == 1
    assert rows[0].function_role == "orchestrator"
    assert rows[0].input_tokens == 100


def test_on_chat_model_start_captures_metadata(patch_session):
    """ChatOpenAI/ChatAnthropic dispatch on_chat_model_start, not on_llm_start.
    Regression: without this hook, no metadata is captured and the end record
    is dropped.
    """
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid = uuid4()
    handler.on_chat_model_start({}, [], run_id=rid, metadata=_meta("agent_conservative"))
    handler.on_llm_end(_llm_result(80, 40), run_id=rid)  # no metadata kwarg

    with Session(bind=patch_session) as s:
        row = s.execute(select(LLMUsageModel)).scalar_one()
    assert row.function_role == "agent_conservative"
    assert row.input_tokens == 80
    assert row.output_tokens == 40


def test_callback_concurrent_run_ids_isolated(patch_session):
    from sqlalchemy.orm import Session

    handler = UsageCallbackHandler()
    rid_a = uuid4()
    rid_b = uuid4()
    handler.on_llm_start({}, [], run_id=rid_a, metadata=_meta("a"))
    time.sleep(0.005)
    handler.on_llm_start({}, [], run_id=rid_b, metadata=_meta("b"))
    handler.on_llm_end(_llm_result(100, 50), run_id=rid_a, metadata=_meta("a"))
    handler.on_llm_end(_llm_result(200, 100), run_id=rid_b, metadata=_meta("b"))

    with Session(bind=patch_session) as s:
        rows = s.execute(select(LLMUsageModel)).scalars().all()
    assert len(rows) == 2
    roles = {r.function_role for r in rows}
    assert roles == {"a", "b"}
