from __future__ import annotations

from polaris.debate.domain.agent_message import AgentMessage, ResponseType


def detect_stance_change_with_refute(
    r1_messages: tuple[AgentMessage, ...],
    r2_messages: tuple[AgentMessage, ...],
) -> bool:
    r1_by = {m.agent: m for m in r1_messages}
    r2_by = {m.agent: m for m in r2_messages}
    changed = {a for a in r1_by if a in r2_by and r1_by[a].stance != r2_by[a].stance}
    if not changed:
        return False
    for msg in r2_messages:
        for r in msg.responds_to:
            if r.type is ResponseType.refute and r.agent in changed:
                return True
    return False
