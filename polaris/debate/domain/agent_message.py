from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AgentName(StrEnum):
    conservative = "conservative"
    quality_of_life = "quality_of_life"
    investments = "investments"


class Stance(StrEnum):
    favorable = "favorable"
    against = "against"
    conditional = "conditional"
    need_info = "need_info"


class Confidence(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class ResponseType(StrEnum):
    refute = "refute"
    complement = "complement"
    concede = "concede"


@dataclass(frozen=True)
class RespondsToRef:
    agent: AgentName
    argument_idx: int
    type: ResponseType


@dataclass(frozen=True)
class AgentMessage:
    agent: AgentName
    round: int
    stance: Stance
    confidence: Confidence
    key_arguments: tuple[str, ...]
    data_used: tuple[str, ...] = ()
    responds_to: tuple[RespondsToRef, ...] = ()
    conditions: tuple[str, ...] = ()
    missing_info: tuple[str, ...] = ()

    def is_high_confidence(self) -> bool:
        return self.confidence is Confidence.high

    def cites_data(self) -> bool:
        return len(self.data_used) > 0

    def responds_to_refute(self) -> bool:
        return any(r.type is ResponseType.refute for r in self.responds_to)

    def requires_user_input(self) -> bool:
        return self.stance is Stance.need_info
