from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AlertTrigger:
    alert_id: str
    dedup_key: str
    payload: dict[str, Any] = field(default_factory=dict)
