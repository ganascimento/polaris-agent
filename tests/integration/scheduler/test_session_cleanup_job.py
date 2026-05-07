"""Tests for session_cleanup cron job (feature 51)."""

from __future__ import annotations

import importlib
import io
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session
from telegram.error import TelegramError

from polaris.entrypoints.scheduler import registry, runner
from polaris.infra.config import get_settings
from polaris.infra.db.enums import ConversationState, DebateStatus
from polaris.infra.db.models.conversation_session import ConversationSessionModel
from polaris.infra.db.models.debate_session import DebateSessionModel


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()
    registry._reset_for_tests()
    runner._reset_for_tests()
    yield
    runner._reset_for_tests()
    registry._reset_for_tests()
    get_settings.cache_clear()


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


@pytest.fixture()
def db(integration_db_session: Session, monkeypatch) -> Session:
    integration_db_session.execute(text("DELETE FROM conversation_session"))
    integration_db_session.execute(text("DELETE FROM debate_session"))
    integration_db_session.flush()
    from polaris.infra.db import engine as _engine_module

    @contextmanager
    def fake_get_session():
        yield integration_db_session

    monkeypatch.setattr(_engine_module, "get_session", fake_get_session)
    yield integration_db_session
    integration_db_session.rollback()


def _force_reload() -> None:
    from polaris.entrypoints.scheduler import jobs as jobs_pkg

    importlib.reload(jobs_pkg.session_cleanup)


def _patch_bot(monkeypatch, *, async_mock: AsyncMock | None = None) -> AsyncMock:
    bot = MagicMock()
    bot.send_message = async_mock or AsyncMock()
    monkeypatch.setattr("polaris.entrypoints.scheduler.jobs.session_cleanup._get_bot", lambda: bot)
    return bot.send_message


def _make_conversation(
    db: Session,
    *,
    user_id: int,
    state: ConversationState,
    age_minutes: int,
    state_payload: dict | None = None,
) -> None:
    when = datetime.now(UTC) - timedelta(minutes=age_minutes)
    db.add(
        ConversationSessionModel(
            telegram_user_id=user_id,
            state=state,
            state_payload=state_payload,
            recent_exchanges=[],
            state_updated_at=when,
            last_message_at=when,
        )
    )
    db.flush()


def _make_debate(
    db: Session,
    *,
    debate_id: str,
    user_id: int,
    status: DebateStatus,
    age_hours: int,
) -> None:
    when = datetime.now(UTC) - timedelta(hours=age_hours)
    db.add(
        DebateSessionModel(
            id=debate_id,
            telegram_user_id=user_id,
            snapshot_data={},
            r1_messages=None,
            r2_messages=None,
            pending_question=None,
            status=status,
            created_at=when,
            updated_at=when,
        )
    )
    db.flush()


def test_job_registered() -> None:
    _force_reload()
    matches = [
        cron
        for cron, fn in registry._REGISTERED_JOBS
        if fn.__module__.endswith("session_cleanup") and fn.__name__ == "run_session_cleanup"
    ]
    assert matches == ["*/5 * * * *"]


def test_run_resets_and_notifies_pt_br(db: Session, monkeypatch) -> None:
    _make_conversation(
        db,
        user_id=42,
        state=ConversationState.awaiting_confirmation,
        age_minutes=31,
        state_payload={"awaiting": "confirm"},
    )
    db.commit()
    _force_reload()
    send = _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))

    send.assert_awaited_once()
    args, kwargs = send.call_args
    assert kwargs["chat_id"] == 42
    assert "30 min" in kwargs["text"] or "minuto" in kwargs["text"]

    db.expire_all()
    row = db.get(ConversationSessionModel, 42)
    assert row.state == ConversationState.idle


def test_run_abandons_paused_debate(db: Session, monkeypatch) -> None:
    _make_debate(
        db, debate_id="d1", user_id=42, status=DebateStatus.paused_awaiting_user, age_hours=25
    )
    db.commit()
    _force_reload()
    send = _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))

    db.expire_all()
    row = db.get(DebateSessionModel, "d1")
    assert row.status == DebateStatus.abandoned
    send.assert_awaited_once()


def test_run_silent_running_debate(db: Session, monkeypatch) -> None:
    _make_debate(db, debate_id="d1", user_id=42, status=DebateStatus.running, age_hours=25)
    db.commit()
    _force_reload()
    send = _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))

    db.expire_all()
    row = db.get(DebateSessionModel, "d1")
    assert row.status == DebateStatus.abandoned
    send.assert_not_awaited()


def test_run_dedup_conversation_and_debate(db: Session, monkeypatch) -> None:
    _make_conversation(
        db,
        user_id=42,
        state=ConversationState.awaiting_debate_answer,
        age_minutes=31,
        state_payload={"debate_id": "d1"},
    )
    _make_debate(
        db, debate_id="d1", user_id=42, status=DebateStatus.paused_awaiting_user, age_hours=25
    )
    db.commit()
    _force_reload()
    send = _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))

    assert send.await_count == 1


def test_run_continues_when_send_fails(db: Session, log_sink: io.StringIO, monkeypatch) -> None:
    _make_conversation(
        db,
        user_id=42,
        state=ConversationState.awaiting_confirmation,
        age_minutes=31,
        state_payload={"awaiting": "confirm"},
    )
    db.commit()
    fail = AsyncMock(side_effect=TelegramError("boom"))
    _patch_bot(monkeypatch, async_mock=fail)

    _force_reload()
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))

    db.expire_all()
    row = db.get(ConversationSessionModel, 42)
    assert row.state == ConversationState.idle
    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "notify failed" in output


def test_run_idempotent(db: Session, log_sink: io.StringIO, monkeypatch) -> None:
    _make_conversation(
        db,
        user_id=42,
        state=ConversationState.awaiting_confirmation,
        age_minutes=31,
        state_payload={"awaiting": "confirm"},
    )
    db.commit()
    _force_reload()
    _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))
    log_sink.truncate(0)
    log_sink.seek(0)
    run_session_cleanup(now=datetime.now(UTC))

    output = log_sink.getvalue()
    assert "fired" not in output


def test_run_locale_en_us(db: Session, monkeypatch) -> None:
    _make_conversation(
        db,
        user_id=42,
        state=ConversationState.awaiting_confirmation,
        age_minutes=31,
        state_payload={"awaiting": "confirm"},
    )
    db.commit()
    from polaris.infra.i18n.service import LocaleConfigService

    LocaleConfigService(db).set("en-US")
    db.commit()

    _force_reload()
    send = _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))

    text_msg = send.call_args.kwargs["text"]
    assert "30 minutes" in text_msg or "min" in text_msg


def test_run_callable_directly(db: Session, monkeypatch) -> None:
    _patch_bot(monkeypatch)
    _force_reload()
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))


def test_run_does_nothing_when_within_ttl(db: Session, monkeypatch) -> None:
    _make_conversation(
        db,
        user_id=42,
        state=ConversationState.awaiting_confirmation,
        age_minutes=10,
        state_payload={"awaiting": "confirm"},
    )
    db.commit()
    _force_reload()
    send = _patch_bot(monkeypatch)
    from polaris.entrypoints.scheduler.jobs.session_cleanup import run_session_cleanup

    run_session_cleanup(now=datetime.now(UTC))
    send.assert_not_awaited()
    db.expire_all()
    row = db.get(ConversationSessionModel, 42)
    assert row.state == ConversationState.awaiting_confirmation
