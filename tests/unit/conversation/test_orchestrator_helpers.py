from datetime import UTC, datetime

from polaris.conversation._orchestrator_helpers import (
    build_system_prompt,
    render_budget_exceeded,
    render_tool_failed,
)
from polaris.conversation.domain.conversation_session import Exchange


def _ex(user: str, bot: str) -> Exchange:
    return Exchange(user=user, bot=bot, ts=datetime(2026, 4, 29, tzinfo=UTC))


def test_build_system_prompt_includes_locale():
    prompt = build_system_prompt("pt-BR", [])
    assert "Respond in pt-BR" in prompt
    assert "route_to_<group>" in prompt


def test_build_system_prompt_includes_today_preamble():
    fixed = datetime(2026, 5, 6, tzinfo=UTC)
    prompt = build_system_prompt("pt-BR", [], now=fixed)
    assert "Current date: 2026-05-06" in prompt


def test_build_system_prompt_omits_recent_when_empty():
    prompt = build_system_prompt("pt-BR", [])
    assert "Recent conversation" not in prompt


def test_build_system_prompt_includes_recent_exchanges():
    prompt = build_system_prompt("en-US", [_ex("hi", "hello"), _ex("bye", "see ya")])
    assert "Recent conversation" in prompt
    assert "user: hi" in prompt
    assert "bot: hello" in prompt
    assert "user: bye" in prompt
    assert "bot: see ya" in prompt


def test_build_system_prompt_truncates_to_last_10():
    exchanges = [_ex(f"u{i}", f"b{i}") for i in range(15)]
    prompt = build_system_prompt("pt-BR", exchanges)
    # First 5 should not appear
    assert "user: u0" not in prompt
    assert "user: u4" not in prompt
    # Last 10 should
    assert "user: u5" in prompt
    assert "user: u14" in prompt


def test_build_system_prompt_advertises_file_and_audio_capabilities():
    # Without these, the LLM answers "I can't read files" to capability questions.
    prompt = build_system_prompt("pt-BR", [])
    for marker in (
        "Fixed-expense spreadsheet",
        "Credit-card invoice",
        "Bank statement",
        "Voice messages",
        "do not say you cannot read files",
    ):
        assert marker in prompt, f"missing capability marker: {marker!r}"


def test_build_system_prompt_describes_each_tool_group():
    prompt = build_system_prompt("pt-BR", [])
    for group in ("expenses", "cards", "forecasts", "alerts", "analysis", "system"):
        assert f"- {group}" in prompt, f"missing group description: {group!r}"


def test_build_system_prompt_includes_grounding_rule():
    """Numeric/state answers must come from a tool call this turn — protects
    against hallucinated totals based on stale history."""
    prompt = build_system_prompt("pt-BR", [])
    assert "Grounding rule" in prompt
    assert "values, totals, counts" in prompt
    assert "Do not infer numbers from earlier turns" in prompt


def test_build_system_prompt_includes_capability_rule():
    """Yes/no capability questions must consult the tool catalog instead of
    relying on priors — protects against fabricated 'I cannot do X' refusals
    when a tool actually supports X via its parameters."""
    prompt = build_system_prompt("pt-BR", [])
    assert "Capability rule" in prompt
    assert "do not invent limitations" in prompt
    assert "attempt the action with a tool call instead of refusing" in prompt


def test_render_tool_failed_uses_t_for_locale():
    msg = render_tool_failed("foo", "invalid_args", "bad date", "pt-BR")
    assert "foo" in msg
    assert "bad date" in msg


def test_render_budget_exceeded_uses_t_for_locale():
    msg = render_budget_exceeded("5.00", "10.00", "pt-BR")
    assert "5.00" in msg
    assert "10.00" in msg
