from __future__ import annotations

from typing import Any

from polaris.db.enums import LLMProvider

# Anthropic ephemeral prompt-cache breakpoint. Five-minute TTL by default; the
# whole request prefix up to this marker becomes cacheable. Anthropic silently
# ignores the marker when the cumulative cached prefix is below the model
# minimum (1024 tokens for Sonnet/Opus, 2048 for Haiku) — safe to apply to
# any sized prompt.
EPHEMERAL: dict[str, str] = {"type": "ephemeral"}


def supports_cache_markers(provider: LLMProvider) -> bool:
    """True for providers whose SDK accepts explicit cache_control markers.

    OpenAI applies prompt caching automatically when the prefix is stable
    (>1024 tokens, no markers needed). Gemini exposes caching via a separate
    Cached Content API that we don't wire up here. Both are no-ops in this
    helper layer.
    """
    return provider == LLMProvider.anthropic


def cache_kwargs(provider: LLMProvider) -> dict[str, Any]:
    """Kwargs to merge into `llm.invoke(...)` (or `.bind(...)`) so that
    Anthropic places a cache breakpoint on the last eligible message block,
    making the system + tools + prior-messages prefix cacheable across calls
    that share that prefix (e.g. tool-loop iterations within one turn, or
    the three rounds of one debate agent over the same snapshot).
    """
    if supports_cache_markers(provider):
        return {"cache_control": EPHEMERAL}
    return {}


def detect_provider(chat: Any) -> LLMProvider | None:
    """Walk a chat model (or RunnableBinding wrapping one) to find the
    provider stamped by `get_llm()` in metadata. Returns None if not found —
    callers should treat None as "no caching, fall back to plain string".
    Used by paths where threading the configured provider through the call
    chain would be intrusive (e.g. debate agents that take an opaque
    `llm_factory`).
    """
    seen: set[int] = set()
    while chat is not None and id(chat) not in seen:
        seen.add(id(chat))
        md = getattr(chat, "metadata", None)
        if isinstance(md, dict):
            value = md.get("provider")
            if isinstance(value, str):
                try:
                    return LLMProvider(value)
                except ValueError:
                    return None
        chat = getattr(chat, "bound", None)
    return None


def cached_text_blocks(
    static_text: str,
    dynamic_text: str = "",
    *,
    provider: LLMProvider,
) -> str | list[dict[str, Any]]:
    """Return content suitable for SystemMessage/HumanMessage:
    - Anthropic: list of two blocks (static cached, dynamic uncached) so the
      static prefix matches across turns even when `dynamic_text` (today's
      date, recent history) varies.
    - Other providers: concatenated string; OpenAI's automatic caching kicks
      in if the static prefix happens to be stable.
    """
    if not supports_cache_markers(provider):
        if dynamic_text:
            return f"{static_text}\n\n{dynamic_text}" if static_text else dynamic_text
        return static_text
    blocks: list[dict[str, Any]] = []
    if static_text:
        blocks.append(
            {"type": "text", "text": static_text, "cache_control": EPHEMERAL}
        )
    if dynamic_text:
        blocks.append({"type": "text", "text": dynamic_text})
    return blocks
