from loguru import logger
from telegram.ext import Application, ApplicationBuilder

from polaris.entrypoints.bot.handlers import register_handlers
from polaris.infra.config import get_settings


def _build_application() -> Application:
    settings = get_settings()
    return (
        ApplicationBuilder()
        .token(settings.telegram_bot_token)
        .read_timeout(90)
        .write_timeout(90)
        .connect_timeout(10)
        .pool_timeout(10)
        .build()
    )


def run_bot() -> None:
    application = _build_application()
    register_handlers(application)
    logger.info("polaris bot starting (long-polling)")
    try:
        application.run_polling()
    finally:
        logger.info("polaris bot shutdown complete")


def run_bot_sync() -> None:
    run_bot()
