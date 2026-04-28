from loguru import logger
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from polaris.bot.gateway import authorize_or_log
from polaris.bot.sender import send_message

_AUTHORIZED_REPLY = "polaris bot is online and authorized"


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat is None:
        logger.warning("telegram inbound without effective_chat: update_id={}", update.update_id)
        return
    if not authorize_or_log(update):
        return
    await send_message(context.bot, chat.id, _AUTHORIZED_REPLY)


def register_handlers(application: Application) -> None:
    application.add_handler(MessageHandler(filters.ALL, handle_message))
