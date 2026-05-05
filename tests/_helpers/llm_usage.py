from datetime import datetime, timezone
from decimal import Decimal

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel


def seed_llm_usage(
    session,
    *,
    role: str = "orchestrator",
    model: str = "claude-sonnet-4-6",
    cost: Decimal = Decimal("0"),
    ts: datetime | None = None,
    error: str | None = None,
    in_tokens: int = 10,
    out_tokens: int = 20,
    provider: LLMProvider = LLMProvider.anthropic,
) -> LLMUsageModel:
    row = LLMUsageModel(
        timestamp=ts or datetime.now(timezone.utc),
        function_role=role,
        provider=provider,
        model=model,
        input_tokens=in_tokens,
        output_tokens=out_tokens,
        latency_ms=100,
        cost_estimate=cost,
        error=error,
    )
    session.add(row)
    session.commit()
    return row
