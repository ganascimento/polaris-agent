from __future__ import annotations

from dataclasses import dataclass

from polaris.infra.config import get_settings


@dataclass(frozen=True)
class DebateTimeouts:
    global_deadline_s: float = 150.0
    r1_total_s: float = 45.0
    r2_per_agent_s: float = 25.0
    r3_per_agent_s: float = 25.0
    formatter_s: float = 10.0


def get_default_timeouts() -> DebateTimeouts:
    s = get_settings()
    return DebateTimeouts(
        global_deadline_s=s.debate_global_deadline_s,
        r1_total_s=s.debate_r1_timeout_s,
        r2_per_agent_s=s.debate_r2_per_agent_timeout_s,
        r3_per_agent_s=s.debate_r3_per_agent_timeout_s,
        formatter_s=s.debate_formatter_timeout_s,
    )
