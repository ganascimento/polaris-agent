from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from polaris.db.enums import DebateStatus
from polaris.debate.domain.snapshot import Snapshot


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

    def inject_user_context(self, question: str, answer: str) -> None:
        self.snapshot = self.snapshot.with_user_context(question, answer)
        self.updated_at = datetime.now(UTC)
