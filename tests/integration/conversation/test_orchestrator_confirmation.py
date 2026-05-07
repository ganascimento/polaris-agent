"""Confirmation protocol for destructive tools."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from polaris.conversation.orchestrator import run_orchestrator
from polaris.infra.db.enums import ConversationState, LLMProvider
from polaris.infra.db.models.conversation_session import ConversationSessionModel
from polaris.infra.llm.service import LLMConfigService
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import TOOL_GROUPS


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _seed_llm_config(cli_db):
    _engine, get_session = cli_db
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
    template_id: int
    confirm: bool = False


def _make_destructive_tool(call_log: list[dict]) -> Any:
    def _impl(template_id: int, confirm: bool = False) -> Result:
        call_log.append({"template_id": template_id, "confirm": confirm})
        if not confirm:
            return Result.from_fail(
                ResultCode.permission_denied,
                f"deletar template {template_id}",
            )
        return Result.from_ok({"message": "Template deletado.", "template_id": template_id})

    return StructuredTool.from_function(
        name="delete_template",
        description="deletes a template",
        func=_impl,
        args_schema=_Args,
    )


class _FakeLLM:
    def __init__(self, responses: list[AIMessage]) -> None:
        self.responses = list(responses)

    def bind_tools(self, tools: list[Any]) -> _FakeLLM:
        return self

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_destructive_tool_requests_confirmation(cli_db, monkeypatch):
    _engine, get_session = cli_db
    call_log: list[dict] = []
    tool = _make_destructive_tool(call_log)
    original = TOOL_GROUPS["expenses"].get_tools
    TOOL_GROUPS["expenses"].get_tools = lambda ctx: [tool]
    try:
        fake = _FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "route_to_expenses",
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
                            "name": "delete_template",
                            "args": {"template_id": 7},
                            "id": "t1",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake,
        )
        response = await run_orchestrator("delete template 7", 99, now=_now())
        assert "deletar template 7" in response
        # Tool was called once with confirm=False
        assert call_log == [{"template_id": 7, "confirm": False}]

        # State should be awaiting_confirmation with kind=tool_confirmation
        with get_session() as session:
            row = session.get(ConversationSessionModel, 99)
            assert row is not None
            assert row.state == ConversationState.awaiting_confirmation
            assert row.state_payload is not None
            assert row.state_payload["kind"] == "tool_confirmation"
            assert row.state_payload["tool"] == "delete_template"
            assert row.state_payload["args"] == {"template_id": 7}
    finally:
        TOOL_GROUPS["expenses"].get_tools = original


@pytest.mark.asyncio
async def test_resume_after_affirmative_confirmation(cli_db, monkeypatch):
    _engine, get_session = cli_db
    call_log: list[dict] = []
    tool = _make_destructive_tool(call_log)
    original = TOOL_GROUPS["expenses"].get_tools
    TOOL_GROUPS["expenses"].get_tools = lambda ctx: [tool]
    try:
        # First turn: ask for destructive action.
        fake = _FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "route_to_expenses",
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
                            "name": "delete_template",
                            "args": {"template_id": 7},
                            "id": "t1",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake,
        )
        await run_orchestrator("delete template 7", 99, now=_now())

        # Second turn: user replies "sim" — no LLM should be called.
        fake2 = _FakeLLM([])
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake2,
        )
        response = await run_orchestrator("sim", 99, now=_now())
        assert "deletado" in response.lower() or "Template" in response

        # Tool was called twice: once with confirm=False, once with confirm=True
        assert call_log[-1] == {"template_id": 7, "confirm": True}

        with get_session() as session:
            row = session.get(ConversationSessionModel, 99)
            assert row.state == ConversationState.idle
    finally:
        TOOL_GROUPS["expenses"].get_tools = original


@pytest.mark.asyncio
async def test_cancel_on_negative_confirmation(cli_db, monkeypatch):
    _engine, get_session = cli_db
    call_log: list[dict] = []
    tool = _make_destructive_tool(call_log)
    original = TOOL_GROUPS["expenses"].get_tools
    TOOL_GROUPS["expenses"].get_tools = lambda ctx: [tool]
    try:
        fake = _FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "route_to_expenses",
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
                            "name": "delete_template",
                            "args": {"template_id": 7},
                            "id": "t1",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake,
        )
        await run_orchestrator("delete template 7", 99, now=_now())

        fake2 = _FakeLLM([])
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake2,
        )
        response = await run_orchestrator("não", 99, now=_now())
        assert "cancel" in response.lower()
        # Tool not called the second time
        assert len(call_log) == 1

        with get_session() as session:
            row = session.get(ConversationSessionModel, 99)
            assert row.state == ConversationState.idle
    finally:
        TOOL_GROUPS["expenses"].get_tools = original


@pytest.mark.asyncio
async def test_ambiguous_confirmation_keeps_state(cli_db, monkeypatch):
    _engine, get_session = cli_db
    call_log: list[dict] = []
    tool = _make_destructive_tool(call_log)
    original = TOOL_GROUPS["expenses"].get_tools
    TOOL_GROUPS["expenses"].get_tools = lambda ctx: [tool]
    try:
        fake = _FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "route_to_expenses",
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
                            "name": "delete_template",
                            "args": {"template_id": 7},
                            "id": "t1",
                            "type": "tool_call",
                        }
                    ],
                ),
            ]
        )
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake,
        )
        await run_orchestrator("delete template 7", 99, now=_now())

        fake2 = _FakeLLM([])
        monkeypatch.setattr(
            "polaris.conversation.orchestrator.get_llm",
            lambda role: fake2,
        )
        response = await run_orchestrator("talvez", 99, now=_now())
        # Should ask the user to clarify
        assert "sim" in response.lower() or "não" in response.lower() or "no" in response.lower()
        assert len(call_log) == 1  # tool not invoked again

        with get_session() as session:
            row = session.get(ConversationSessionModel, 99)
            assert row.state == ConversationState.awaiting_confirmation
            assert row.state_payload["kind"] == "tool_confirmation"
    finally:
        TOOL_GROUPS["expenses"].get_tools = original
