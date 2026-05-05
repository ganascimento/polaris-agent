from __future__ import annotations

from typing import Any, TypedDict


class DebateGraphState(TypedDict, total=False):
    debate_id: str
    telegram_user_id: int
    snapshot: dict[str, Any]
    r1_messages: list[dict[str, Any]]
    r2_messages: list[dict[str, Any]]
    r3_messages: list[dict[str, Any]]
    pending_question: dict[str, Any] | None
    verdict: dict[str, Any] | None
    formatted_response: str | None
    status: str
