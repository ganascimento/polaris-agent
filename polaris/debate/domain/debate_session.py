from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from polaris.debate.domain.snapshot import Snapshot
from polaris.infra.db.enums import DebateStatus


@dataclass
class DebateSession:
    id: str
    telegram_user_id: int
    snapshot: Snapshot
    status: DebateStatus
    r1_messages: list[Any] | None = None
    r2_messages: list[Any] | None = None
    r3_messages: list[Any] | None = None
    verdict_data: dict[str, Any] | None = None
    pending_question: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
