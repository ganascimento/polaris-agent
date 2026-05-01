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
    ContextTypes,
    MessageHandler,
    filters,
)

from polaris.bot.gateway import authorize_or_log
from polaris.bot.handlers.callback_handler import handle_callback
from polaris.bot.handlers.file_handler import handle_document
from polaris.bot.handlers.voice_handler import handle_voice
from polaris.conversation.orchestrator import run_orchestrator
from polaris.db import engine as _engine_module
from polaris.db.enums import ConversationState
from polaris.db.models.conversation_session import ConversationSessionModel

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

    response = await run_orchestrator(message.text, user.id)
    await message.reply_text(response)


def register_handlers(application: Application) -> None:
    application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))


__all__ = [
    "handle_callback",
    "handle_document",
    "handle_message",
    "handle_voice",
    "register_handlers",
]
