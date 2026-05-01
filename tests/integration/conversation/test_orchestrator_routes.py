"""Parametric test: each `route_to_<group>` dispatches to the correct group."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from polaris.conversation.orchestrator import run_orchestrator
from polaris.db.enums import LLMProvider
from polaris.llm.service import LLMConfigService
from polaris.tools.envelope import Result
from polaris.tools.registry import TOOL_GROUPS

GROUPS = ["alerts", "analysis", "cards", "expenses", "forecasts", "system"]


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _seed_llm_config(cli_db):
    engine, get_session = cli_db
    with get_session() as session:
        LLMConfigService(session).save(LLMProvider.openai, "gpt-4o-mini", "sk-fake-1234567")
        session.commit()
    yield


@pytest.fixture(autouse=True)
def _force_locale(monkeypatch):
    monkeypatch.setattr(
        "polaris.conversation.orchestrator.LocaleConfigService.current_static",
        classmethod(lambda cls: "pt-BR"),
    )


class _Args(BaseModel):
    pass


def _make_marker_tool(group_name: str) -> Any:
    def _impl() -> Result:
        return Result.from_ok({"group": group_name})

    return StructuredTool.from_function(
        name=f"marker_{group_name}",
        description=f"marks {group_name}",
        func=_impl,
        args_schema=_Args,
    )


class _FakeLLM:
    def __init__(self, responses: list[AIMessage]) -> None:
        self.responses = list(responses)
        self.bound_tool_names: list[list[str]] = []

    def bind_tools(self, tools: list[Any]) -> "_FakeLLM":
        self.bound_tool_names.append([t.name for t in tools])
        return self

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        return self.responses.pop(0)


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.asyncio
async def test_each_route_to_dispatches_correct_group(cli_db, monkeypatch, group: str):
    marker = _make_marker_tool(group)
    original_get_tools = TOOL_GROUPS[group].get_tools
    TOOL_GROUPS[group].get_tools = lambda ctx: [marker]
    try:
        fake = _FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": f"route_to_{group}",
                            "args": {},
                            "id": "r1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": f"marker_{group}",
                            "args": {},
                            "id": "t1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content=f"resolved-{group}"),
            ]
        )
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake,
        )
        response = await run_orchestrator(f"hint for {group}", 99, now=_now())
        assert response == f"resolved-{group}"
        # Turn 1: bound to 6 meta-tools
        assert len(fake.bound_tool_names[0]) == 6
        assert all(n.startswith("route_to_") for n in fake.bound_tool_names[0])
        # Turn 2: bound to the marker tool
        assert fake.bound_tool_names[1] == [f"marker_{group}"]
    finally:
        TOOL_GROUPS[group].get_tools = original_get_tools
