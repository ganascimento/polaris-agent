from loguru import logger
from telegram import Update

from polaris.infra.config import get_settings
from polaris.infra.db.engine import get_session
from polaris.users.service import AuthorizedUserService


def is_authorized(telegram_user_id: int, authorized_ids: list[int]) -> bool:
    if not authorized_ids:
        return False
    return telegram_user_id in authorized_ids


def _resolve_authorized_ids() -> list[int]:
    try:
        with get_session() as session:
            db_ids = AuthorizedUserService(session).list_ids()
    except Exception as exc:
        logger.error("authorized users resolve failed: {}", exc)
        db_ids = []
    if db_ids:
        return db_ids
    return list(get_settings().authorized_telegram_ids)


def authorize_or_log(update: Update) -> bool:
    user = update.effective_user
    if user is None:
        return False

    authorized = _resolve_authorized_ids()

    if not authorized:
        logger.info(
            "[BOOTSTRAP] received message from telegram_user_id={} — add this id to "
            "AUTHORIZED_TELEGRAM_IDS to authorize",
            user.id,
        )
        return False

    if user.id in authorized:
        return True

    logger.warning("unauthorized telegram_user_id={} ignored", user.id)
    return False
