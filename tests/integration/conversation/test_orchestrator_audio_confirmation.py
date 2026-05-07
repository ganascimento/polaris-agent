"""Audio confirmation branch — orchestrator resumes with cached transcript."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from polaris.conversation.orchestrator import run_orchestrator
from polaris.conversation.service import ConversationSessionService
from polaris.infra.db.enums import ConversationState, LLMProvider
from polaris.infra.db.models.conversation_session import ConversationSessionModel
from polaris.infra.llm.service import LLMConfigService


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _seed_llm_config(cli_db):
    _engine, get_session = cli_db
    with get_session() as session:
        LLMConfigService(session).save(LLMProvider.openai, "gpt-4o-mini", "sk-fake-1234567")
        session.commit()
    yield


@pytest.fixture(autouse=True)
def _force_locale(monkeypatch):
    monkeypatch.setattr(
        "polaris.conversation.orchestrator.LocaleConfigService.current_static",
        classmethod(lambda cls: "pt-BR"),
    )


def _seed_audio_confirmation(get_session, uid: int, transcript: str) -> None:
    with get_session() as session:
        ConversationSessionService(session).set_state(
            uid,
            state=ConversationState.awaiting_confirmation,
            payload={"kind": "audio_confirmation", "transcript": transcript},
            now=_now(),
        )
        session.commit()


@pytest.mark.asyncio
async def test_audio_confirmation_yes_invokes_with_cached_transcript(cli_db, monkeypatch):
    _engine, get_session = cli_db
    _seed_audio_confirmation(get_session, 99, "qual meu saldo")

    captured: list[str] = []

    async def fake_execute(*args, **kwargs):
        # signature: (cached_group, service, uid, message, locale, recent, now)
        captured.append(args[3])
        return "saldo: R$ 1.000"

    monkeypatch.setattr(
        "polaris.conversation.orchestrator._execute_in_group",
        fake_execute,
    )

    monkeypatch.setattr(
        "polaris.conversation.orchestrator._classify_group",
        lambda *a, **kw: _async_return("expenses"),
    )

    response = await run_orchestrator("sim", 99, now=_now())

    assert response == "saldo: R$ 1.000"
    assert captured == ["qual meu saldo"]

    with get_session() as session:
        row = session.get(ConversationSessionModel, 99)
        assert row.state == ConversationState.idle


@pytest.mark.asyncio
async def test_audio_confirmation_no_resets_and_replies_canceled(cli_db, monkeypatch):
    _engine, get_session = cli_db
    _seed_audio_confirmation(get_session, 99, "paguei o aluguel")

    async def fake_execute(*args, **kwargs):
        raise AssertionError("orchestrator should not invoke execute on rejection")

    monkeypatch.setattr(
        "polaris.conversation.orchestrator._execute_in_group",
        fake_execute,
    )

    response = await run_orchestrator("não", 99, now=_now())

    assert response  # non-empty cancel message
    with get_session() as session:
        row = session.get(ConversationSessionModel, 99)
        assert row.state == ConversationState.idle


@pytest.mark.asyncio
async def test_audio_confirmation_ambiguous_keeps_state(cli_db, monkeypatch):
    _engine, get_session = cli_db
    _seed_audio_confirmation(get_session, 99, "paguei o aluguel")

    async def fake_execute(*args, **kwargs):
        raise AssertionError("orchestrator should not invoke execute on ambiguous")

    monkeypatch.setattr(
        "polaris.conversation.orchestrator._execute_in_group",
        fake_execute,
    )

    response = await run_orchestrator("talvez", 99, now=_now())

    assert response
    with get_session() as session:
        row = session.get(ConversationSessionModel, 99)
        assert row.state == ConversationState.awaiting_confirmation
        assert row.state_payload["kind"] == "audio_confirmation"
        assert row.state_payload["transcript"] == "paguei o aluguel"


async def _async_return(value):
    return value
