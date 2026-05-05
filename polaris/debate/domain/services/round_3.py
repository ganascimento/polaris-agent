from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from dataclasses import dataclass
from typing import Literal

from loguru import logger

from polaris.debate.agents._base import AgentVisibility, BaseAgent
from polaris.debate.domain.agent_message import AgentMessage, AgentName
from polaris.debate.domain.exceptions import AgentMessageInvalidError, Round1ConfigError
from polaris.debate.domain.services._stance_change import detect_stance_change_with_refute
from polaris.debate.domain.snapshot import Snapshot

_FIXED_ORDER: tuple[AgentName, ...] = (
    AgentName.conservative,
    AgentName.quality_of_life,
    AgentName.investments,
)
_REQUIRED_AGENTS = frozenset(_FIXED_ORDER)


@dataclass(frozen=True)
class Round3Failure:
    agent: AgentName
    reason: Literal["invalid", "exception", "missing_responds_to", "timeout"]
    detail: str


@dataclass(frozen=True)
class Round3Result:
    messages: tuple[AgentMessage, ...]
    failures: tuple[Round3Failure, ...]
    triggered: bool


class Round3Runner:
    def __init__(self, *, agents: tuple[BaseAgent, ...]) -> None:
        if len(agents) != 3:
            raise Round1ConfigError(f"R3 requires exactly 3 agents, got {len(agents)}")
        names = {a.agent_name for a in agents}
        if names != _REQUIRED_AGENTS:
            raise Round1ConfigError(
                f"R3 agents must cover {sorted(n.value for n in _REQUIRED_AGENTS)}"
            )
        by_name = {a.agent_name: a for a in agents}
        self._ordered = tuple(by_name[n] for n in _FIXED_ORDER)

    def run(
        self,
        *,
        snapshot: Snapshot,
        r1_messages: tuple[AgentMessage, ...],
        r2_messages: tuple[AgentMessage, ...],
        deadline_s: float = 25.0,
    ) -> Round3Result:
        if not detect_stance_change_with_refute(r1_messages, r2_messages):
            return Round3Result(messages=(), failures=(), triggered=False)

        produced: list[AgentMessage] = []
        failures: list[Round3Failure] = []

        for agent in self._ordered:
            visibility = AgentVisibility(
                round=3,
                r1_messages=r1_messages,
                r2_messages=r2_messages,
                r2_partial_in_round=tuple(produced),
            )
            inner = ThreadPoolExecutor(max_workers=1)
            try:
                fut = inner.submit(
                    agent.decide,
                    snapshot=snapshot,
                    visibility=visibility,
                    deadline_s=deadline_s,
                )
                msg = fut.result(timeout=deadline_s)
            except FutTimeout:
                fut.cancel()
                failures.append(
                    Round3Failure(
                        agent=agent.agent_name,
                        reason="timeout",
                        detail=f"exceeded {deadline_s}s",
                    )
                )
                logger.warning(
                    "round 3 agent failure: agent_name={} reason=timeout",
                    agent.agent_name.value,
                )
                continue
            except AgentMessageInvalidError as exc:
                failures.append(
                    Round3Failure(agent=agent.agent_name, reason="invalid", detail=str(exc))
                )
                logger.warning(
                    "round 3 agent failure: agent_name={} reason=invalid detail={}",
                    agent.agent_name.value,
                    exc,
                )
                continue
            except Exception as exc:  # noqa: BLE001
                failures.append(
                    Round3Failure(agent=agent.agent_name, reason="exception", detail=str(exc))
                )
                logger.warning(
                    "round 3 agent failure: agent_name={} reason=exception detail={}",
                    agent.agent_name.value,
                    exc,
                )
                continue
            finally:
                inner.shutdown(wait=False, cancel_futures=True)

            if not msg.responds_to:
                failures.append(
                    Round3Failure(
                        agent=agent.agent_name,
                        reason="missing_responds_to",
                        detail="empty responds_to in R3",
                    )
                )
                logger.warning(
                    "round 3 agent failure: agent_name={} reason=missing_responds_to",
                    agent.agent_name.value,
                )
                continue

            produced.append(msg)

        return Round3Result(
            messages=tuple(produced),
            failures=tuple(failures),
            triggered=True,
        )
