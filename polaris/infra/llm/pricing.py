from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from loguru import logger

from polaris.infra.db.enums import LLMProvider


@dataclass(frozen=True)
class ModelPrice:
    price_in_per_1k: Decimal
    price_out_per_1k: Decimal


# Pricing snapshot abril/2026 — atualizar com `git pull` + restart.
# Sources: openai.com/api/pricing, docs.anthropic.com/.../pricing, ai.google.dev/pricing.
PRICING_TABLE: dict[tuple[LLMProvider, str], ModelPrice] = {
    (LLMProvider.openai, "gpt-4o-mini"): ModelPrice(Decimal("0.000150"), Decimal("0.000600")),
    (LLMProvider.openai, "gpt-4o"): ModelPrice(Decimal("0.0025"), Decimal("0.0100")),
    (LLMProvider.anthropic, "claude-sonnet-4-6"): ModelPrice(Decimal("0.003"), Decimal("0.015")),
    (LLMProvider.anthropic, "claude-opus-4-7"): ModelPrice(Decimal("0.005"), Decimal("0.025")),
    (LLMProvider.gemini, "gemini-2.5-flash"): ModelPrice(Decimal("0.000300"), Decimal("0.002500")),
    (LLMProvider.gemini, "gemini-2.5-pro"): ModelPrice(Decimal("0.00125"), Decimal("0.01000")),
}

_SIX_DECIMALS = Decimal("0.000001")
_warned_unknown: set[tuple[LLMProvider, str]] = set()


def is_known(provider: LLMProvider, model: str) -> bool:
    return (provider, model) in PRICING_TABLE


def cost_estimate(
    provider: LLMProvider,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("token counts must be non-negative")
    price = PRICING_TABLE.get((provider, model))
    if price is None:
        key = (provider, model)
        if key not in _warned_unknown:
            logger.warning(
                "unknown LLM pricing: provider={} model={} — assuming cost 0",
                provider,
                model,
            )
            _warned_unknown.add(key)
        return Decimal("0").quantize(_SIX_DECIMALS, rounding=ROUND_HALF_UP)
    total = (
        Decimal(input_tokens) / Decimal(1000) * price.price_in_per_1k
        + Decimal(output_tokens) / Decimal(1000) * price.price_out_per_1k
    )
    return total.quantize(_SIX_DECIMALS, rounding=ROUND_HALF_UP)
