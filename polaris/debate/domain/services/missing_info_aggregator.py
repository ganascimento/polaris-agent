from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from polaris.debate.domain.agent_message import AgentMessage, AgentName

_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "of",
        "for",
        "in",
        "on",
        "with",
        "to",
        "and",
        "or",
        "your",
        "my",
        "this",
        "that",
        "what",
        "how",
        "do",
        "does",
        "us",
        "user",
        "tell",
    }
)
_TOPIC_KEY_TOKENS = 3


def _normalize(text: str) -> tuple[str, ...]:
    clean = "".join(c.lower() if c.isalnum() or c.isspace() else " " for c in text)
    tokens = [t for t in clean.split() if t and t not in _STOPWORDS]
    return tuple(sorted(tokens))


def _topic_key(tokens: tuple[str, ...]) -> str:
    return " ".join(tokens[:_TOPIC_KEY_TOKENS])


@dataclass(frozen=True)
class AggregatedQuestion:
    topic: str
    requesting_agents: tuple[AgentName, ...]
    original_phrasings: tuple[str, ...]


@dataclass(frozen=True)
class MissingInfoOutcome:
    kind: Literal["pause", "continue_with_caveat", "no_missing_info"]
    pause_question: AggregatedQuestion | None = None
    solo_requests: tuple[AggregatedQuestion, ...] = field(default_factory=tuple)


_ORDERED_AGENTS = (
    AgentName.conservative,
    AgentName.quality_of_life,
    AgentName.investments,
)


class MissingInfoAggregator:
    def aggregate(self, messages: tuple[AgentMessage, ...]) -> MissingInfoOutcome:
        by_agent = {m.agent: m for m in messages}
        collected: list[tuple[AgentName, str, str]] = []  # (agent, key, original)
        for a in _ORDERED_AGENTS:
            msg = by_agent.get(a)
            if msg is None:
                continue
            for info in msg.missing_info:
                tokens = _normalize(info)
                if not tokens:
                    continue
                collected.append((a, _topic_key(tokens), info))

        if not collected:
            return MissingInfoOutcome(kind="no_missing_info")

        groups: dict[str, list[tuple[AgentName, str]]] = {}
        for agent, key, original in collected:
            groups.setdefault(key, []).append((agent, original))

        pause_candidates = [
            (key, items) for key, items in groups.items() if len({a for a, _ in items}) >= 2
        ]
        if pause_candidates:
            pause_candidates.sort(key=lambda kv: (-len({a for a, _ in kv[1]}), kv[0]))
            best_key, best_items = pause_candidates[0]
            agents = tuple(sorted({a for a, _ in best_items}, key=lambda x: x.value))
            phrasings = tuple(o for _, o in best_items)
            return MissingInfoOutcome(
                kind="pause",
                pause_question=AggregatedQuestion(
                    topic=best_key,
                    requesting_agents=agents,
                    original_phrasings=phrasings,
                ),
            )

        solos: list[AggregatedQuestion] = []
        for key, items in sorted(groups.items()):
            # Sort agents deterministically so caveat detail is stable across
            # otherwise-identical runs (sets iterate in insertion order in
            # CPython 3.7+, but relying on that is brittle).
            agents = tuple(sorted({a for a, _ in items}, key=lambda x: x.value))
            phrasings = tuple(o for _, o in items)
            solos.append(
                AggregatedQuestion(
                    topic=key,
                    requesting_agents=agents,
                    original_phrasings=phrasings,
                )
            )
        return MissingInfoOutcome(
            kind="continue_with_caveat",
            solo_requests=tuple(solos),
        )
