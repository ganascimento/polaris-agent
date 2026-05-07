from __future__ import annotations

from typing import Literal

from loguru import logger

from polaris.alerts.domain.services.triggers import AlertTrigger
from polaris.infra.i18n.translator import t

Header = Literal["morning", "evening", "generic"]


def format_triggers_fallback(
    triggers: list[AlertTrigger],
    *,
    locale: str,
    header: Header = "generic",
) -> str:
    if not triggers:
        return ""

    header_text = t(f"alerts.header.{header}", locale=locale)
    sections: list[str] = [header_text]

    grouped: dict[str, list[AlertTrigger]] = {}
    order: list[str] = []
    for trig in triggers:
        if trig.alert_id not in grouped:
            grouped[trig.alert_id] = []
            order.append(trig.alert_id)
        grouped[trig.alert_id].append(trig)

    for alert_id in order:
        lines: list[str] = []
        key = f"alerts.{alert_id}.line"
        for trig in grouped[alert_id]:
            line = t(key, locale=locale, **trig.payload)
            if line == key or "{" in line:
                logger.error(
                    "alert_formatter: missing i18n key or payload field key={} payload_keys={}",
                    key,
                    list(trig.payload),
                )
                line = f"[{alert_id}] {trig.payload}"
            lines.append(line)
        sections.append("\n".join(lines))

    return "\n\n".join(sections)
