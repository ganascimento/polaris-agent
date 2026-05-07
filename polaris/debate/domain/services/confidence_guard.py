from __future__ import annotations

import dataclasses

from polaris.debate.domain.agent_message import AgentMessage, Confidence
from polaris.debate.domain.snapshot import DataQuality

# See judge.py:_CRITICAL_CAVEAT_FIELDS — keep these two sets in sync.
_CRITICAL_FIELDS: frozenset[str] = frozenset({"cashflow_projection"})


def apply_data_quality_guard(message: AgentMessage, data_quality: DataQuality) -> AgentMessage:
    if message.confidence is not Confidence.high:
        return message
    has_critical = any(c.field in _CRITICAL_FIELDS for c in data_quality.caveats)
    if not has_critical:
        return message
    return dataclasses.replace(message, confidence=Confidence.medium)
