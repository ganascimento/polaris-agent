from __future__ import annotations

import asyncio
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger
from telegram import Update
from telegram.ext import ContextTypes

from polaris.conversation.orchestrator import run_orchestrator
from polaris.conversation.service import ConversationSessionService
from polaris.entrypoints.bot.gateway import authorize_or_log
from polaris.entrypoints.bot.handlers._format import strip_markdown
from polaris.entrypoints.bot.handlers._typing import typing_indicator
from polaris.entrypoints.bot.sender import safe_reply
from polaris.infra.audio import AudioBackendUnavailableError, AudioTranscriptionError, transcribe
from polaris.infra.config import get_settings
from polaris.infra.db import engine as _engine_module
from polaris.infra.db.enums import ConversationState
from polaris.infra.i18n.service import LocaleConfigService
from polaris.infra.i18n.translator import t


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat is None:
        return
    if not authorize_or_log(update):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    payload = message.voice or message.audio
    if payload is None:
        return

    settings = get_settings()
    locale = LocaleConfigService.current_static()

    duration = getattr(payload, "duration", 0) or 0
    if duration > settings.audio_max_duration_seconds:
        await message.reply_text(
            t("bot.audio_too_long", locale=locale, max=settings.audio_max_duration_seconds)
        )
        return

    file_size = getattr(payload, "file_size", 0) or 0
    if file_size > settings.audio_max_size_bytes:
        await message.reply_text(
            t(
                "bot.audio_too_large",
                locale=locale,
                max_mb=settings.audio_max_size_bytes // (1024 * 1024),
            )
        )
        return

    logger.info(
        "voice received uid={} duration={}s file_size={}",
        user.id,
        duration,
        file_size,
    )

    tmp_dir = Path(tempfile.mkdtemp(prefix="polaris-voice-"))
    tmp_path = tmp_dir / "voice.oga"
    try:
        async with typing_indicator(chat):
            try:
                file = await context.bot.get_file(payload.file_id)
                await file.download_to_drive(custom_path=str(tmp_path))
            except Exception:
                logger.exception("voice download failed uid={}", user.id)
                await message.reply_text(t("bot.audio_transcription_failed", locale=locale))
                return

            try:
                transcription = await asyncio.to_thread(transcribe, tmp_path, language="pt")
            except AudioBackendUnavailableError:
                logger.exception("voice transcription unavailable uid={}", user.id)
                await message.reply_text(t("bot.audio_backend_unavailable", locale=locale))
                return
            except AudioTranscriptionError:
                logger.exception("voice transcription failed uid={}", user.id)
                await message.reply_text(t("bot.audio_transcription_failed", locale=locale))
                return

            transcript = transcription.text.strip()
            if not transcript:
                logger.info(
                    "voice handled uid={} confidence={:.2f} action=empty_transcript",
                    user.id,
                    transcription.confidence,
                )
                await message.reply_text(t("bot.audio_transcription_failed", locale=locale))
                return

            if transcription.confidence < settings.audio_confidence_threshold:
                try:
                    with _engine_module.get_session() as session:
                        try:
                            ConversationSessionService(session).set_state(
                                user.id,
                                state=ConversationState.awaiting_confirmation,
                                payload={
                                    "kind": "audio_confirmation",
                                    "transcript": transcript,
                                },
                                now=datetime.now(UTC),
                            )
                            session.commit()
                        except Exception:
                            session.rollback()
                            raise
                except Exception:
                    logger.exception("voice low-confidence state persist failed uid={}", user.id)
                    await message.reply_text(t("bot.audio_transcription_failed", locale=locale))
                    return
                logger.info(
                    "voice handled uid={} confidence={:.2f} action=confirmation_requested",
                    user.id,
                    transcription.confidence,
                )
                await message.reply_text(
                    t("bot.audio_low_confidence", locale=locale, text=transcript)
                )
                return

            response = await run_orchestrator(transcript, user.id)
            logger.info(
                "voice handled uid={} confidence={:.2f} action=direct",
                user.id,
                transcription.confidence,
            )
            await safe_reply(message, strip_markdown(response))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
