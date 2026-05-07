from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from loguru import logger
from sqlalchemy.orm import Session
from telegram import Bot
from telegram.error import TelegramError

from polaris.alerts.domain.services.formatter import AlertFormatterService
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.alerts.repository import AlertHistoryRepository
from polaris.alerts.service import AlertCatalogService
from polaris.infra.config import get_settings
from polaris.infra.i18n.service import LocaleConfigService
from polaris.users.repository import AuthorizedUserRepository

Header = Literal["morning", "evening", "generic"]


@dataclass(frozen=True)
class AlertDispatchResult:
    triggers: list[AlertTrigger]
    sent: bool


_BOT_SINGLETON: Bot | None = None


def _get_bot_lazy() -> Bot:
    global _BOT_SINGLETON
    if _BOT_SINGLETON is None:
        _BOT_SINGLETON = Bot(token=get_settings().telegram_bot_token)
    return _BOT_SINGLETON


class AlertDispatcher:
    def __init__(
        self,
        session: Session,
        *,
        bot: Bot | None = None,
        catalog: AlertCatalogService | None = None,
        formatter: AlertFormatterService | None = None,
        history=None,
        authorized_users: AuthorizedUserRepository | None = None,
        locale_service: LocaleConfigService | None = None,
    ) -> None:
        self._session = session
        self._bot = bot or _get_bot_lazy()
        self._catalog = catalog or AlertCatalogService(session)
        self._formatter = formatter or AlertFormatterService(session)
        self._history = history if history is not None else AlertHistoryRepository(session)
        self._users = authorized_users or AuthorizedUserRepository(session)
        self._locale = locale_service or LocaleConfigService(session)

    def run(self, *, now: datetime, header: Header) -> AlertDispatchResult:
        triggers = self._catalog.evaluate(today=now.date())
        if not triggers:
            logger.info("alerts: nothing to send")
            return AlertDispatchResult(triggers=[], sent=False)

        new = self._history.filter_new(triggers, now=now)
        if not new:
            logger.info("alerts: all dedup'd")
            return AlertDispatchResult(triggers=[], sent=False)

        locale = self._locale.current()
        message = self._formatter.format(new, locale=locale, header=header)
        if not message:
            logger.info("alerts: empty formatted message")
            return AlertDispatchResult(triggers=new, sent=False)

        chat_id = self._resolve_chat_id()
        if chat_id is None:
            logger.warning("alerts: no authorized user; skipping send")
            self._history.persist_with_notified_at(new, triggered_at=now, notified_at=None)
            return AlertDispatchResult(triggers=new, sent=False)

        notified: datetime | None = now
        try:
            asyncio.run(self._bot.send_message(chat_id=chat_id, text=message))
        except TelegramError:
            logger.exception("alerts: send_message failed")
            notified = None

        self._history.persist_with_notified_at(new, triggered_at=now, notified_at=notified)
        return AlertDispatchResult(triggers=new, sent=notified is not None)

    def _resolve_chat_id(self) -> int | None:
        users = self._users.list_all()
        if users:
            return users[0].telegram_user_id
        env_ids = get_settings().authorized_telegram_ids
        if env_ids:
            return env_ids[0]
        return None
