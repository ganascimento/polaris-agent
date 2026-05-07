from __future__ import annotations

import dataclasses
import json
from abc import ABC
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger

from polaris.debate.domain.agent_message import AgentMessage, AgentName
from polaris.debate.domain.services.confidence_guard import apply_data_quality_guard
from polaris.debate.domain.snapshot import Snapshot
from polaris.debate.mapper import AgentMessageMapper, SnapshotMapper
from polaris.debate.schemas.agent_message import AgentMessage as PydanticAgentMessage
from polaris.llm import structured_output, with_today


@dataclass(frozen=True)
class AgentVisibility:
    round: Literal[1, 2, 3]
    r1_messages: tuple[AgentMessage, ...] = ()
    r2_messages: tuple[AgentMessage, ...] = ()
    partial_in_round: tuple[AgentMessage, ...] = ()

    def __post_init__(self) -> None:
        if self.round == 2 and not self.r1_messages:
            raise ValueError("R1 messages required in round 2")
        if self.round == 3:
            if not self.r1_messages:
                raise ValueError("R1 messages required in round 3")
            if not self.r2_messages:
                raise ValueError("R2 messages required in round 3")


def _msg_to_dump(msg: AgentMessage) -> dict[str, Any]:
    return AgentMessageMapper.to_json(msg)


class BaseAgent(ABC):
    agent_name: ClassVar[AgentName]
    system_prompt: ClassVar[str]

    def __init__(self, *, llm_factory: Callable[..., Any], log_role: str) -> None:
        self._llm_factory = llm_factory
        self._log_role = log_role

    @property
    def log_role(self) -> str:
        return self._log_role

    def decide(
        self,
        *,
        snapshot: Snapshot,
        visibility: AgentVisibility,
        deadline_s: float = 25.0,
    ) -> AgentMessage:
        _ = deadline_s  # accepted; actual enforcement is feature 65
        prompt_user = self._format_user_prompt(snapshot, visibility)
        chat = self._llm_factory(role=self._log_role)
        messages = [
            SystemMessage(content=with_today(self.system_prompt)),
            HumanMessage(content=prompt_user),
        ]
        pyd_msg = structured_output(chat, PydanticAgentMessage, messages)
        domain_msg = AgentMessageMapper.to_domain(pyd_msg)

        if domain_msg.agent != self.agent_name:
            logger.warning(
                "agent override applied: llm_returned={} expected={}",
                domain_msg.agent.value,
                self.agent_name.value,
            )
            domain_msg = dataclasses.replace(domain_msg, agent=self.agent_name)

        if domain_msg.round != visibility.round:
            logger.warning(
                "round override applied: llm_returned={} expected={}",
                domain_msg.round,
                visibility.round,
            )
            domain_msg = dataclasses.replace(domain_msg, round=visibility.round)

        return apply_data_quality_guard(domain_msg, snapshot.data_quality)

    def _format_user_prompt(self, snapshot: Snapshot, visibility: AgentVisibility) -> str:
        snapshot_json = json.dumps(
            SnapshotMapper.to_prompt_dict(snapshot, agent_name=self.agent_name.value),
            separators=(",", ":"),
        )
        visibility_block = self._format_visibility(visibility)
        instructions = (
            f"Respond using the AgentMessage schema. "
            f"Set agent='{self.agent_name.value}', round={visibility.round}."
        )
        return (
            "# Snapshot\n"
            f"{snapshot_json}\n\n"
            "# Prior agent messages\n"
            f"{visibility_block}\n\n"
            "# Instructions\n"
            f"{instructions}"
        )

    @staticmethod
    def _format_visibility(visibility: AgentVisibility) -> str:
        if visibility.round == 1:
            return "<no prior messages>"
        parts: list[str] = []
        if visibility.r1_messages:
            parts.append("## Round 1 messages")
            parts.append(
                json.dumps([_msg_to_dump(m) for m in visibility.r1_messages], separators=(",", ":"))
            )
        if visibility.round == 2:
            parts.append("## Round 2 messages so far")
            parts.append(
                json.dumps(
                    [_msg_to_dump(m) for m in visibility.partial_in_round],
                    separators=(",", ":"),
                )
            )
        else:  # round == 3
            if visibility.r2_messages:
                parts.append("## Round 2 messages")
                parts.append(
                    json.dumps(
                        [_msg_to_dump(m) for m in visibility.r2_messages],
                        separators=(",", ":"),
                    )
                )
            parts.append("## Round 3 messages so far")
            parts.append(
                json.dumps(
                    [_msg_to_dump(m) for m in visibility.partial_in_round],
                    separators=(",", ":"),
                )
            )
        return "\n".join(parts)
