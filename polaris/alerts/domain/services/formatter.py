from __future__ import annotations

import json
from dataclasses import asdict

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from sqlalchemy.orm import Session

from polaris.alerts.domain.services._fallback_formatter import (
    Header,
    format_triggers_fallback,
)
from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.config import get_settings
from polaris.llm import (
    BudgetExceededError,
    StructuredOutputError,
    get_llm,
    structured_output,
    with_today,
)
from polaris.schemas.alert_formatter import AlertFormatterOutput

_SYSTEM_PROMPT = (
    "You are a friendly financial assistant. Consolidate the JSON alert payloads "
    "into a single short Telegram message in {locale}. Keep it warm, under 600 "
    "characters, group items by topic, no markdown headers. Output the final "
    "message as the `message` field of the structured output."
)

_warned_disabled = False


class AlertFormatterService:
    def __init__(self, session: Session | None = None) -> None:
        self._session = session

    def format(
        self,
        triggers: list[AlertTrigger],
        *,
        locale: str,
        header: Header = "generic",
    ) -> str:
        if not triggers:
            return ""

        if not get_settings().alert_formatter_enabled:
            self._warn_once_disabled()
            return format_triggers_fallback(triggers, locale=locale, header=header)

        try:
            chat = get_llm("alert_formatter", session=self._session)
            payload_json = json.dumps([asdict(trig) for trig in triggers], ensure_ascii=False)
            messages = [
                SystemMessage(content=with_today(_SYSTEM_PROMPT.format(locale=locale))),
                HumanMessage(content=payload_json),
            ]
            out = structured_output(chat, AlertFormatterOutput, messages)
            assert isinstance(out, AlertFormatterOutput)
            logger.info(
                "alert_formatter ok triggers_count={} output_len={}",
                len(triggers),
                len(out.message),
            )
            return out.message
        except BudgetExceededError:
            return self._fallback(triggers, locale, header, reason="budget")
        except StructuredOutputError:
            return self._fallback(triggers, locale, header, reason="schema")
        except Exception:
            logger.exception("alert_formatter unexpected error")
            return self._fallback(triggers, locale, header, reason="unknown")

    @staticmethod
    def _fallback(triggers: list[AlertTrigger], locale: str, header: Header, *, reason: str) -> str:
        logger.warning("alert_formatter falling back: {}", reason)
        return format_triggers_fallback(triggers, locale=locale, header=header)

    def _warn_once_disabled(self) -> None:
        global _warned_disabled
        if not _warned_disabled:
            logger.warning("alert_formatter falling back: disabled")
            _warned_disabled = True
