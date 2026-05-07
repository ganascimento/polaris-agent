from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from polaris.infra.audio import AudioTranscriptionFailedError, Transcription


def _make_voice_update(uid: int, *, voice=None, audio=None, message_text=None):
    update = MagicMock()
    update.update_id = 1
    update.effective_user = MagicMock(id=uid)
    update.effective_chat = MagicMock(id=uid)
    message = MagicMock()
    message.voice = voice
    message.audio = audio
    message.text = message_text
    message.reply_text = AsyncMock()
    update.effective_message = message
    return update, message


def _voice_object(file_id="vfile", duration=3, file_size=1024):
    v = MagicMock()
    v.file_id = file_id
    v.duration = duration
    v.file_size = file_size
    return v


def _ptb_context(downloaded_path: Path | None = None):
    ctx = MagicMock()
    bot = MagicMock()
    file_obj = AsyncMock()

    async def _download(custom_path):
        if downloaded_path is not None:
            Path(custom_path).write_bytes(b"fake-audio")
        return Path(custom_path)

    file_obj.download_to_drive = AsyncMock(side_effect=_download)
    bot.get_file = AsyncMock(return_value=file_obj)
    ctx.bot = bot
    return ctx, bot


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from polaris.infra.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_handle_voice_unauthorized_does_not_download(mocker):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=False)
    update, message = _make_voice_update(uid=42, voice=_voice_object())
    ctx, bot = _ptb_context()

    await voice_handler.handle_voice(update, ctx)

    bot.get_file.assert_not_called()
    message.reply_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_handle_voice_rejects_long_audio(mocker):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    update, message = _make_voice_update(uid=42, voice=_voice_object(duration=400))
    ctx, bot = _ptb_context()

    await voice_handler.handle_voice(update, ctx)

    bot.get_file.assert_not_called()
    message.reply_text.assert_awaited_once()
    assert "longo" in message.reply_text.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_handle_voice_rejects_large_file(mocker):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    big = _voice_object(duration=10, file_size=21 * 1024 * 1024)
    update, message = _make_voice_update(uid=42, voice=big)
    ctx, bot = _ptb_context()

    await voice_handler.handle_voice(update, ctx)

    bot.get_file.assert_not_called()
    message.reply_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_handle_voice_high_confidence_calls_orchestrator(mocker, tmp_path):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    mocker.patch.object(
        voice_handler,
        "transcribe",
        return_value=Transcription(
            text="qual meu saldo", language="pt", confidence=0.9, duration_seconds=2.0
        ),
    )
    run_orch = mocker.patch.object(
        voice_handler,
        "run_orchestrator",
        new_callable=AsyncMock,
        return_value="saldo: R$ X",
    )

    update, message = _make_voice_update(uid=42, voice=_voice_object())
    ctx, _bot = _ptb_context(downloaded_path=tmp_path / "x.oga")

    await voice_handler.handle_voice(update, ctx)

    run_orch.assert_awaited_once()
    args, _ = run_orch.await_args
    assert args[0] == "qual meu saldo"
    assert args[1] == 42
    message.reply_text.assert_awaited_once_with("saldo: R$ X")


@pytest.mark.asyncio
async def test_handle_voice_low_confidence_persists_state_and_asks_confirmation(mocker, tmp_path):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    mocker.patch.object(
        voice_handler,
        "transcribe",
        return_value=Transcription(
            text="paguei o aluguel", language="pt", confidence=0.4, duration_seconds=2.0
        ),
    )
    run_orch = mocker.patch.object(voice_handler, "run_orchestrator", new_callable=AsyncMock)

    fake_session = MagicMock()
    fake_session.commit = MagicMock()
    fake_session.rollback = MagicMock()

    class _Ctx:
        def __enter__(self):
            return fake_session

        def __exit__(self, *exc):
            return False

    mocker.patch(
        "polaris.entrypoints.bot.handlers.voice_handler._engine_module.get_session",
        return_value=_Ctx(),
    )

    persisted = []

    class FakeService:
        def __init__(self, session):
            pass

        def set_state(self, uid, *, state, payload, now):
            persisted.append((uid, state, payload))

    mocker.patch.object(voice_handler, "ConversationSessionService", FakeService)

    update, message = _make_voice_update(uid=42, voice=_voice_object())
    ctx, _bot = _ptb_context(downloaded_path=tmp_path / "x.oga")

    await voice_handler.handle_voice(update, ctx)

    run_orch.assert_not_awaited()
    assert len(persisted) == 1
    uid, state, payload = persisted[0]
    assert uid == 42
    assert payload["kind"] == "audio_confirmation"
    assert payload["transcript"] == "paguei o aluguel"
    fake_session.commit.assert_called()
    message.reply_text.assert_awaited_once()
    assert "paguei o aluguel" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_handle_voice_empty_transcript_fails_without_confirmation(mocker, tmp_path):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    mocker.patch.object(voice_handler.LocaleConfigService, "current_static", return_value="pt-BR")
    mocker.patch.object(
        voice_handler,
        "transcribe",
        return_value=Transcription(
            text="   ", language="pt", confidence=0.95, duration_seconds=2.0
        ),
    )
    run_orch = mocker.patch.object(voice_handler, "run_orchestrator", new_callable=AsyncMock)
    get_session = mocker.patch(
        "polaris.entrypoints.bot.handlers.voice_handler._engine_module.get_session"
    )

    update, message = _make_voice_update(uid=42, voice=_voice_object())
    ctx, _bot = _ptb_context(downloaded_path=tmp_path / "x.oga")

    await voice_handler.handle_voice(update, ctx)

    run_orch.assert_not_awaited()
    get_session.assert_not_called()
    message.reply_text.assert_awaited_once()
    assert "transcrever" in message.reply_text.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_handle_voice_deletes_temp_file_in_finally(mocker, tmp_path):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    mocker.patch.object(
        voice_handler,
        "transcribe",
        side_effect=AudioTranscriptionFailedError("boom"),
    )

    captured: dict[str, Path] = {}

    async def _download(custom_path):
        Path(custom_path).write_bytes(b"x")
        captured["path"] = Path(custom_path)
        return Path(custom_path)

    ctx = MagicMock()
    file_obj = AsyncMock()
    file_obj.download_to_drive = AsyncMock(side_effect=_download)
    bot = MagicMock()
    bot.get_file = AsyncMock(return_value=file_obj)
    ctx.bot = bot

    update, message = _make_voice_update(uid=42, voice=_voice_object())

    await voice_handler.handle_voice(update, ctx)

    assert "path" in captured
    assert not captured["path"].exists()
    assert not captured["path"].parent.exists()
    message.reply_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_handle_voice_logs_without_transcript_text(mocker, tmp_path, caplog):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    mocker.patch.object(
        voice_handler,
        "transcribe",
        return_value=Transcription(
            text="senha do banco é 1234", language="pt", confidence=0.9, duration_seconds=2.0
        ),
    )
    mocker.patch.object(
        voice_handler, "run_orchestrator", new_callable=AsyncMock, return_value="ok"
    )

    update, _msg = _make_voice_update(uid=42, voice=_voice_object())
    ctx, _bot = _ptb_context(downloaded_path=tmp_path / "x.oga")

    import logging

    from loguru import logger

    handler_id = logger.add(
        lambda msg: caplog.records.append(
            logging.LogRecord(
                name="loguru",
                level=logging.INFO,
                pathname="",
                lineno=0,
                msg=str(msg),
                args=(),
                exc_info=None,
            )
        ),
        level="DEBUG",
    )
    try:
        caplog.clear()
        await voice_handler.handle_voice(update, ctx)
        for record in caplog.records:
            assert "senha do banco" not in record.msg
    finally:
        logger.remove(handler_id)


@pytest.mark.asyncio
async def test_handle_voice_handles_audio_message_object(mocker, tmp_path):
    from polaris.entrypoints.bot.handlers import voice_handler

    mocker.patch.object(voice_handler, "authorize_or_log", return_value=True)
    mocker.patch.object(
        voice_handler,
        "transcribe",
        return_value=Transcription(text="oi", language="pt", confidence=0.9, duration_seconds=1.0),
    )
    run_orch = mocker.patch.object(
        voice_handler, "run_orchestrator", new_callable=AsyncMock, return_value="resp"
    )

    update, message = _make_voice_update(uid=42, voice=None, audio=_voice_object())
    ctx, _bot = _ptb_context(downloaded_path=tmp_path / "x.oga")

    await voice_handler.handle_voice(update, ctx)
    run_orch.assert_awaited_once()
