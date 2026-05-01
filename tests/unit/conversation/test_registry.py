import subprocess
import sys
from datetime import UTC, datetime

import pytest

import polaris.tools  # noqa: F401 — side-effect: registers 6 stubs
from polaris.tools.registry import (
    TOOL_GROUPS,
    ToolContext,
    ToolGroup,
    all_group_names,
    get_group,
    register_group,
)


def test_six_stubs_auto_registered():
    assert set(all_group_names()) == {
        "expenses",
        "cards",
        "forecasts",
        "alerts",
        "analysis",
        "system",
    }


def test_all_group_names_returns_sorted():
    names = all_group_names()
    assert names == sorted(names)


def test_get_group_known_returns_group():
    grp = get_group("expenses")
    assert isinstance(grp, ToolGroup)
    assert grp.name == "expenses"
    assert grp.meta_tool_description


def test_get_group_unknown_returns_none():
    assert get_group("nonexistent") is None


def test_register_group_appends_and_rejects_duplicate():
    name = "__test_only_group__"
    grp = ToolGroup(name=name, meta_tool_description="x", get_tools=lambda ctx=None: [])
    try:
        register_group(grp)
        assert get_group(name) is grp
        with pytest.raises(ValueError, match="already registered"):
            register_group(grp)
    finally:
        TOOL_GROUPS.pop(name, None)


def test_tool_context_carries_uid_locale_now():
    ctx = ToolContext(telegram_user_id=42, locale="pt-BR", now=datetime.now(UTC))
    assert ctx.telegram_user_id == 42
    assert ctx.locale == "pt-BR"
    assert ctx.now.tzinfo is not None


def test_orchestrator_import_registers_default_groups_in_fresh_process():
    script = """
import polaris.conversation.orchestrator  # noqa: F401
from polaris.tools.registry import all_group_names
expected = {"alerts", "analysis", "cards", "expenses", "forecasts", "system"}
assert set(all_group_names()) == expected, all_group_names()
"""
    subprocess.run([sys.executable, "-c", script], check=True)
