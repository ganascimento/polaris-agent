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


def test_render_tool_failed_uses_t_for_locale():
    msg = render_tool_failed("foo", "invalid_args", "bad date", "pt-BR")
    assert "foo" in msg
    assert "bad date" in msg


def test_render_budget_exceeded_uses_t_for_locale():
    msg = render_budget_exceeded("5.00", "10.00", "pt-BR")
    assert "5.00" in msg
    assert "10.00" in msg
