from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AgentNameLiteral = Literal["conservative", "quality_of_life", "investments"]
StanceLiteral = Literal["favorable", "against", "conditional", "need_info"]
ConfidenceLiteral = Literal["low", "medium", "high"]
ResponseTypeLiteral = Literal["refute", "complement", "concede"]
RoundLiteral = Literal[1, 2, 3]


class RespondsTo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: AgentNameLiteral
    argument_idx: int = Field(..., ge=0)
    type: ResponseTypeLiteral


class AgentMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: AgentNameLiteral
    round: RoundLiteral
    stance: StanceLiteral
    confidence: ConfidenceLiteral
    key_arguments: list[str] = Field(..., min_length=1, max_length=5)
    data_used: list[str] = Field(default_factory=list)
    responds_to: list[RespondsTo] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_invariants(self) -> AgentMessage:
        if not self.data_used:
            raise ValueError("data_used must not be empty")
        if self.round in (2, 3) and not self.responds_to:
            raise ValueError(f"responds_to is required in round {self.round}")
        if self.stance == "conditional" and not self.conditions:
            raise ValueError("conditions must not be empty when stance is conditional")
        if self.stance != "conditional" and self.conditions:
            raise ValueError("conditions must be empty unless stance is conditional")
        if self.stance == "need_info" and not self.missing_info:
            raise ValueError("missing_info must not be empty when stance is need_info")
        return self
