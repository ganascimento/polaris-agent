from loguru import logger
from telegram import Update

from polaris.config import get_settings
from polaris.db.engine import get_session
from polaris.users.service import AuthorizedUserService


def is_authorized(telegram_user_id: int, authorized_ids: list[int]) -> bool:
    if not authorized_ids:
        return False
    return telegram_user_id in authorized_ids


def _resolve_authorized_ids() -> list[int]:
    try:
        with get_session() as session:
            db_ids = AuthorizedUserService(session).list_ids()
    except Exception as exc:  # noqa: BLE001 — fallback to env on DB failure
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
            "[BOOTSTRAP] mensagem recebida de telegram_user_id={} — adicione esse ID em "
            "AUTHORIZED_TELEGRAM_IDS pra autorizar",
            user.id,
        )
        return False

    if user.id in authorized:
        return True

    logger.warning("unauthorized telegram_user_id={} ignored", user.id)
    return False
