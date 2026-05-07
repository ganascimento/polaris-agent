from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session
from telegram import Bot
from telegram.error import TelegramError

from polaris.conversation.domain.conversation_session import (
    DEBATE_MAX_DURATION,
    STATE_TTL,
)
from polaris.conversation.service import ConversationSessionService
from polaris.entrypoints.scheduler import scheduled
from polaris.infra.config import get_settings
from polaris.infra.db import engine as _engine_module
from polaris.infra.db.enums import ConversationState, DebateStatus
from polaris.infra.db.models.conversation_session import ConversationSessionModel
from polaris.infra.db.models.debate_session import DebateSessionModel
from polaris.infra.i18n.service import LocaleConfigService
from polaris.infra.i18n.translator import t

_BOT_SINGLETON: Bot | None = None


def _get_bot() -> Bot:
    global _BOT_SINGLETON
    if _BOT_SINGLETON is None:
        _BOT_SINGLETON = Bot(token=get_settings().telegram_bot_token)
    return _BOT_SINGLETON


@scheduled(cron="*/5 * * * *")
def run_session_cleanup(now: datetime | None = None) -> None:
    effective_now = now or datetime.now(UTC)
    with _engine_module.get_session() as session:
        try:
            _process(session, effective_now)
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("session_cleanup failed")
            raise


def _process(session: Session, now: datetime) -> None:
    expired_states = _find_expired_states(session, now)
    expired_debates = _find_expired_debates(session, now)

    state_debate_ids: set[str] = set()
    for s in expired_states:
        payload = s.get("state_payload") or {}
        debate_id = payload.get("debate_id") if isinstance(payload, dict) else None
        if s["state"] == ConversationState.awaiting_debate_answer and debate_id:
            state_debate_ids.add(debate_id)

    locale = LocaleConfigService(session).current()
    bot = _get_bot()

    notified = 0
    for s in expired_states:
        payload = s.get("state_payload") or {}
        debate_id = payload.get("debate_id") if isinstance(payload, dict) else None
        # If the conversation is awaiting a debate that itself has expired,
        # use the abandoned-debate template (one message, not two).
        if (
            s["state"] == ConversationState.awaiting_debate_answer
            and debate_id
            and any(d["id"] == debate_id for d in expired_debates)
        ):
            key = "session_cleanup.debate_abandoned"
        else:
            key = f"session_cleanup.{s['state'].value}"
        if _send_notification(bot, chat_id=s["telegram_user_id"], key=key, locale=locale):
            notified += 1

    for d in expired_debates:
        if d["id"] in state_debate_ids:
            continue  # already notified via the conversation
        if not d["notify"]:
            continue
        if _send_notification(
            bot,
            chat_id=d["telegram_user_id"],
            key="session_cleanup.debate_abandoned",
            locale=locale,
        ):
            notified += 1

    conv_service = ConversationSessionService(session)
    for s in expired_states:
        conv_service.reset_to_idle(s["telegram_user_id"], now=now)

    for d in expired_debates:
        row = session.get(DebateSessionModel, d["id"])
        if row is None or row.status == DebateStatus.abandoned:
            continue
        row.status = DebateStatus.abandoned
        row.updated_at = now

    if expired_states or expired_debates:
        logger.info(
            "session_cleanup fired conversations_reset={} debates_abandoned={}",
            len(expired_states),
            len(expired_debates),
        )
    else:
        logger.debug("session_cleanup: nothing to do")


def _find_expired_states(session: Session, now: datetime) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ConversationSessionModel).where(
            ConversationSessionModel.state != ConversationState.idle,
        )
    ).all()
    out: list[dict[str, Any]] = []
    cutoff = now - STATE_TTL
    for row in rows:
        updated = row.state_updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        if updated < cutoff:
            out.append(
                {
                    "telegram_user_id": row.telegram_user_id,
                    "state": row.state,
                    "state_payload": row.state_payload,
                }
            )
    return out


def _find_expired_debates(session: Session, now: datetime) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(DebateSessionModel).where(
            DebateSessionModel.status.in_(
                (DebateStatus.paused_awaiting_user, DebateStatus.running)
            ),
        )
    ).all()
    out: list[dict[str, Any]] = []
    cutoff = now - DEBATE_MAX_DURATION
    for row in rows:
        updated = row.updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        if updated < cutoff:
            out.append(
                {
                    "id": row.id,
                    "telegram_user_id": row.telegram_user_id,
                    "status": row.status,
                    "notify": row.status == DebateStatus.paused_awaiting_user,
                }
            )
    return out


def _send_notification(bot: Bot, *, chat_id: int, key: str, locale: str) -> bool:
    text = t(key, locale=locale)
    try:
        asyncio.run(bot.send_message(chat_id=chat_id, text=text))
        return True
    except TelegramError:
        logger.warning("session_cleanup: notify failed user={} key={}", chat_id, key)
        return False
    except Exception as exc:
        logger.warning(
            "session_cleanup: notify failed user={} key={} reason={}",
            chat_id,
            key,
            type(exc).__name__,
        )
        return False
