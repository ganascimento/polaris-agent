from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from dataclasses import dataclass
from typing import Literal

from loguru import logger

from polaris.debate.agents._base import AgentVisibility, BaseAgent
from polaris.debate.domain.agent_message import AgentMessage, AgentName
from polaris.debate.domain.exceptions import AgentMessageInvalidError, Round1ConfigError
from polaris.debate.domain.snapshot import Snapshot

_REQUIRED_AGENTS = frozenset(
    {AgentName.conservative, AgentName.quality_of_life, AgentName.investments}
)


@dataclass(frozen=True)
class Round1Failure:
    agent: AgentName
    reason: Literal["invalid", "exception", "timeout"]
    detail: str


@dataclass(frozen=True)
class Round1Result:
    messages: tuple[AgentMessage, ...]
    failures: tuple[Round1Failure, ...]


class Round1Runner:
    def __init__(self, *, agents: tuple[BaseAgent, ...]) -> None:
        if len(agents) != 3:
            raise Round1ConfigError(f"R1 requires exactly 3 agents, got {len(agents)}")
        names = {a.agent_name for a in agents}
        if names != _REQUIRED_AGENTS:
            raise Round1ConfigError(
                f"R1 agents must cover {sorted(n.value for n in _REQUIRED_AGENTS)}, got "
                f"{sorted(n.value for n in names)}"
            )
        self._agents = agents

    def run(self, *, snapshot: Snapshot, deadline_s: float = 45.0) -> Round1Result:
        visibility = AgentVisibility(round=1)

        def _invoke(agent: BaseAgent):
            inner = ThreadPoolExecutor(max_workers=1)
            fut = inner.submit(
                agent.decide,
                snapshot=snapshot,
                visibility=visibility,
                deadline_s=deadline_s,
            )
            try:
                msg = fut.result(timeout=deadline_s)
                return ("ok", agent.agent_name, msg)
            except FutTimeout:
                fut.cancel()
                return ("timeout", agent.agent_name, f"exceeded {deadline_s}s")
            except AgentMessageInvalidError as exc:
                return ("invalid", agent.agent_name, str(exc))
            except Exception as exc:
                return ("exception", agent.agent_name, str(exc))
            finally:
                inner.shutdown(wait=False, cancel_futures=True)

        with ThreadPoolExecutor(max_workers=3) as ex:
            results = list(ex.map(_invoke, self._agents))

        messages: list[AgentMessage] = []
        failures: list[Round1Failure] = []
        for status, name, payload in results:
            if status == "ok":
                messages.append(payload)
            else:
                failures.append(Round1Failure(agent=name, reason=status, detail=payload))
                logger.warning(
                    "round 1 agent failure: agent_name={} reason={} detail={}",
                    name.value,
                    status,
                    payload,
                )

        messages.sort(key=lambda m: m.agent.value)
        failures.sort(key=lambda f: f.agent.value)
        return Round1Result(messages=tuple(messages), failures=tuple(failures))
