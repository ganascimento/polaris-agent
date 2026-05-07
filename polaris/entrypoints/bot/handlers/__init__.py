"""Bot handler package — file uploads, callback queries, and the conversational
text handler that delegates to the orchestrator (feature 33).

`register_handlers` is the single integration point used by `runner.py`.
Order matters: more specific handlers (Document, CallbackQuery) come first
so the TEXT handler only sees plain user messages.
"""

from loguru import logger
from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from polaris.conversation.orchestrator import run_orchestrator
from polaris.entrypoints.bot.gateway import authorize_or_log
from polaris.entrypoints.bot.handlers._format import strip_markdown
from polaris.entrypoints.bot.handlers._typing import typing_indicator
from polaris.entrypoints.bot.handlers.callback_handler import handle_callback
from polaris.entrypoints.bot.handlers.file_handler import handle_document
from polaris.entrypoints.bot.handlers.voice_handler import handle_voice
from polaris.entrypoints.bot.sender import safe_reply
from polaris.infra.db import engine as _engine_module
from polaris.infra.db.enums import ConversationState
from polaris.infra.db.models.conversation_session import ConversationSessionModel
from polaris.infra.i18n import LocaleConfigService
from polaris.infra.i18n.translator import t

_FEATURE_25_PENDING_KINDS = {
    "delta_ambiguous",
    "card_resolution",
    "invoice_ambiguous",
    "statement_ambiguous",
}


def _is_feature_25_state(row: ConversationSessionModel | None) -> bool:
    if row is None:
        return False
    if row.state == ConversationState.awaiting_file_classification:
        return True
    if row.state == ConversationState.awaiting_confirmation:
        payload = row.state_payload or {}
        if payload.get("kind") == "upload":
            return True
        extra = payload.get("extra") or {}
        if extra.get("pending_kind") in _FEATURE_25_PENDING_KINDS:
            return True
    return False


async def handle_start(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/start` command: greet authenticated users; silent for unauthorized.

    The gateway already logs the bootstrap line for unknown ids. Replying to
    outsiders would leak that the bot is alive — same posture as the text
    handler, which returns silently when authorize_or_log returns False.
    """
    if not authorize_or_log(update):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    locale = LocaleConfigService.current_static()
    name = (user.first_name or user.username or "").strip() or "amigo"
    await message.reply_text(
        t("bot.start_greeting", locale=locale, name=name),
        parse_mode="Markdown",
    )


async def handle_message(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat is None:
        logger.warning(
            "telegram inbound without effective_chat: update_id={}",
            update.update_id,
        )
        return
    if not authorize_or_log(update):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not message.text:
        return
    try:
        with _engine_module.get_session() as session:
            row = session.get(ConversationSessionModel, user.id)
            if _is_feature_25_state(row):
                logger.debug(
                    "handle_message: yielding to feature 25 handler (uid={})",
                    user.id,
                )
                return
    except Exception:
        logger.exception("handle_message: state pre-check failed; continuing")

    async with typing_indicator(chat):
        response = await run_orchestrator(message.text, user.id)
    await safe_reply(message, strip_markdown(response))


def register_handlers(application: Application) -> None:
    application.add_handler(CommandHandler("start", handle_start))
    application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))


__all__ = [
    "handle_callback",
    "handle_document",
    "handle_message",
    "handle_start",
    "handle_voice",
    "register_handlers",
]
