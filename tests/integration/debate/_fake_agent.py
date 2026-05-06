"""Test fake for `BaseAgent` used by Round1/Round2/Round3 runner tests.

Each call to `make_fake_agent` returns a fresh subclass of `BaseAgent` with
`agent_name` as ClassVar and `decide` overridden by a behavior callable.
Records the `AgentVisibility` and deadline received on each call.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

from polaris.debate.agents._base import AgentVisibility, BaseAgent
from polaris.debate.domain.agent_message import AgentMessage, AgentName, Confidence, Stance
from polaris.debate.domain.snapshot import Snapshot


def make_fake_agent(
    *,
    agent_name: AgentName,
    behavior: Callable[[Snapshot, AgentVisibility], AgentMessage],
) -> BaseAgent:
    cls = type(
        f"FakeAgent_{agent_name.value}",
        (BaseAgent,),
        {
            "agent_name": agent_name,
            "system_prompt": "fake",
            "decide": _make_decide(behavior),
            "calls": None,
        },
    )
    instance = cls(
        llm_factory=MagicMock(name="fake_factory"),
        log_role=f"agent_{agent_name.value}",
    )
    instance.calls = []
    instance.deadlines = []
    return instance


def _make_decide(behavior: Callable[[Snapshot, AgentVisibility], AgentMessage]):
    def decide(self, *, snapshot, visibility, deadline_s=25.0):
        self.calls.append(visibility)
        self.deadlines.append(deadline_s)
        return behavior(snapshot, visibility)

    return decide


def make_message(
    agent: AgentName,
    *,
    round: int = 1,
    stance: Any = None,
    confidence: Any = None,
    key_arguments: tuple[str, ...] = ("arg",),
    data_used: tuple[str, ...] = ("current_balance",),
    responds_to: tuple = (),
    conditions: tuple[str, ...] = (),
    missing_info: tuple[str, ...] = (),
) -> AgentMessage:
    return AgentMessage(
        agent=agent,
        round=round,
        stance=stance if stance is not None else Stance.favorable,
        confidence=confidence if confidence is not None else Confidence.medium,
        key_arguments=key_arguments,
        data_used=data_used,
        responds_to=responds_to,
        conditions=conditions,
        missing_info=missing_info,
    )
