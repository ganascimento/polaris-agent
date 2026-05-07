from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from polaris.infra.db.enums import LLMProvider


@dataclass
class LLMUsageRecord:
    timestamp: datetime
    function_role: str
    provider: LLMProvider
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_estimate: Decimal
    error: str | None = None
    id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        if not self.function_role:
            raise ValueError("LLMUsageRecord.function_role must not be empty")
        if not self.model:
            raise ValueError("LLMUsageRecord.model must not be empty")
        for name, value in (
            ("input_tokens", self.input_tokens),
            ("output_tokens", self.output_tokens),
            ("latency_ms", self.latency_ms),
        ):
            if value < 0:
                raise ValueError(f"LLMUsageRecord.{name} must be non-negative")
        if self.cost_estimate < Decimal("0"):
            raise ValueError("LLMUsageRecord.cost_estimate must be non-negative")
