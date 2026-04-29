"""Bot handler package — file uploads, callback queries, and a fallback
text echo from feature 07.

`register_handlers` is the single integration point used by `runner.py`.
Order matters: more specific handlers (Document, CallbackQuery) come first
so the ALL fallback only sees text/other messages.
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
from polaris.bot.sender import send_message

_AUTHORIZED_REPLY = "polaris bot is online and authorized"


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat is None:
        logger.warning(
            "telegram inbound without effective_chat: update_id={}",
            update.update_id,
        )
        return
    if not authorize_or_log(update):
        return
    await send_message(context.bot, chat.id, _AUTHORIZED_REPLY)


def register_handlers(application: Application) -> None:
    application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )


__all__ = ["handle_callback", "handle_document", "handle_message", "register_handlers"]
