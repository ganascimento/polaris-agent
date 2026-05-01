"""Integration tests for `run_orchestrator`.

We patch `get_llm` directly to a fake that records calls and emits scripted
`AIMessage` responses. A test-only tool group is registered into the registry
per test and removed in teardown — this avoids polluting the 6 real stubs
and side-stepping the side-effect imports.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from polaris.conversation.orchestrator import run_orchestrator
from polaris.conversation.service import ConversationSessionService
from polaris.conversation.tool_group_cache import set_cached_group
from polaris.db.enums import LLMProvider
from polaris.db.models.conversation_session import ConversationSessionModel
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.llm.budget import BudgetExceededError
from polaris.llm.service import LLMConfigService
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import TOOL_GROUPS


def _now() -> datetime:
    return datetime(2026, 4, 29, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _seed_llm_config(cli_db):
    engine, get_session = cli_db
    with get_session() as session:
        LLMConfigService(session).save(LLMProvider.openai, "gpt-4o-mini", "sk-fake-1234567")
        session.commit()
    yield engine, get_session


@pytest.fixture(autouse=True)
def _force_locale(monkeypatch):
    monkeypatch.setattr(
        "polaris.conversation.orchestrator.LocaleConfigService.current_static",
        classmethod(lambda cls: "pt-BR"),
    )


class _DummyArgs(BaseModel):
    description: str
    confirm: bool = False


def _make_dummy_tool(behavior: list[Result]) -> Any:
    """Create a StructuredTool whose calls consume from `behavior` queue."""
    queue = list(behavior)

    def _impl(description: str, confirm: bool = False) -> Result:
        if not queue:
            return Result.from_ok({"echo": description, "confirmed": confirm})
        return queue.pop(0)

    tool = StructuredTool.from_function(
        name="dummy_tool",
        description="echoes input",
        func=_impl,
        args_schema=_DummyArgs,
    )
    tool._test_queue = queue  # type: ignore[attr-defined]
    return tool


@pytest.fixture()
def test_group():
    """Register a test-only group; remove it on teardown."""
    name = "expenses"  # use real group name so cache hit semantics work
    original_get_tools = TOOL_GROUPS[name].get_tools

    def _setter(tools_factory):
        TOOL_GROUPS[name].get_tools = tools_factory

    yield _setter

    TOOL_GROUPS[name].get_tools = original_get_tools


class _FakeLLM:
    """Fakes a LangChain chat model — `bind_tools` returns self; `ainvoke`
    pops from a scripted response queue."""

    def __init__(self, responses: list[AIMessage]) -> None:
        self.responses = list(responses)
        self.calls: list[list[Any]] = []
        self.bound_tools: list[Any] = []

    def bind_tools(self, tools: list[Any]) -> "_FakeLLM":
        self.bound_tools.append(tools)
        return self

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        self.calls.append(messages)
        if not self.responses:
            return AIMessage(content="(no more scripted responses)")
        return self.responses.pop(0)


def _ai_with_tool_call(name: str, args: dict, call_id: str = "1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


def _ai_text(text: str) -> AIMessage:
    return AIMessage(content=text)


def _patch_llm(monkeypatch, fake: _FakeLLM) -> _FakeLLM:
    monkeypatch.setattr(
        "polaris.conversation.orchestrator.get_llm",
        lambda role: fake,
    )
    return fake


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orchestrator_happy_path_cache_miss(cli_db, monkeypatch, test_group):
    tool = _make_dummy_tool([Result.from_ok({"echo": "rent"})])
    test_group(lambda ctx: [tool])

    fake = _FakeLLM(
        [
            _ai_with_tool_call("route_to_expenses", {}, "r1"),
            _ai_with_tool_call("dummy_tool", {"description": "rent"}, "t1"),
            _ai_text("Done!"),
        ]
    )
    _patch_llm(monkeypatch, fake)

    response = await run_orchestrator("anota R$100 de aluguel", 99, now=_now())
    assert response == "Done!"
    assert len(fake.calls) == 3  # turn 1 + turn 2 with 2 LLM calls


@pytest.mark.asyncio
async def test_orchestrator_cache_hit_skips_turn1(cli_db, monkeypatch, test_group):
    engine, get_session = cli_db
    tool = _make_dummy_tool([Result.from_ok({"echo": "rent"})])
    test_group(lambda ctx: [tool])

    with get_session() as session:
        svc = ConversationSessionService(session)
        set_cached_group(svc, 99, "expenses", now=_now())
        session.commit()

    fake = _FakeLLM(
        [
            _ai_with_tool_call("dummy_tool", {"description": "rent"}, "t1"),
            _ai_text("Cached path!"),
        ]
    )
    _patch_llm(monkeypatch, fake)

    response = await run_orchestrator("rent again", 99, now=_now())
    assert response == "Cached path!"
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_orchestrator_retries_tool_error(cli_db, monkeypatch, test_group):
    tool = _make_dummy_tool(
        [
            Result.from_fail(ResultCode.invalid_args, "missing description"),
            Result.from_ok({"echo": "fixed"}),
        ]
    )
    test_group(lambda ctx: [tool])

    fake = _FakeLLM(
        [
            _ai_with_tool_call("route_to_expenses", {}, "r1"),
            _ai_with_tool_call("dummy_tool", {"description": ""}, "t1"),
            _ai_with_tool_call("dummy_tool", {"description": "rent"}, "t2"),
            _ai_text("Recovered!"),
        ]
    )
    _patch_llm(monkeypatch, fake)

    response = await run_orchestrator("oi", 99, now=_now())
    assert response == "Recovered!"


@pytest.mark.asyncio
async def test_orchestrator_retries_schema_validation_error(cli_db, monkeypatch, test_group):
    tool = _make_dummy_tool([Result.from_ok({"echo": "fixed"})])
    test_group(lambda ctx: [tool])

    fake = _FakeLLM(
        [
            _ai_with_tool_call("route_to_expenses", {}, "r1"),
            _ai_with_tool_call("dummy_tool", {}, "t1"),
            _ai_with_tool_call("dummy_tool", {"description": "rent"}, "t2"),
            _ai_text("Recovered schema!"),
        ]
    )
    _patch_llm(monkeypatch, fake)

    response = await run_orchestrator("oi", 99, now=_now())
    assert response == "Recovered schema!"


@pytest.mark.asyncio
async def test_orchestrator_exhausts_retries(cli_db, monkeypatch, test_group):
    tool = _make_dummy_tool(
        [
            Result.from_fail(ResultCode.invalid_args, "bad 1"),
            Result.from_fail(ResultCode.invalid_args, "bad 2"),
            Result.from_fail(ResultCode.invalid_args, "bad 3"),
        ]
    )
    test_group(lambda ctx: [tool])

    fake = _FakeLLM(
        [
            _ai_with_tool_call("route_to_expenses", {}, "r1"),
            _ai_with_tool_call("dummy_tool", {"description": "x"}, "t1"),
            _ai_with_tool_call("dummy_tool", {"description": "y"}, "t2"),
            _ai_with_tool_call("dummy_tool", {"description": "z"}, "t3"),
        ]
    )
    _patch_llm(monkeypatch, fake)

    response = await run_orchestrator("oi", 99, now=_now())
    assert "dummy_tool" in response
    assert "bad 3" in response


@pytest.mark.asyncio
async def test_orchestrator_budget_exceeded_returns_friendly(cli_db, monkeypatch, test_group):
    tool = _make_dummy_tool([])
    test_group(lambda ctx: [tool])

    fake = MagicMock()
    fake.bind_tools = MagicMock(return_value=fake)
    fake.ainvoke = AsyncMock(
        side_effect=BudgetExceededError(
            current_spend=__import__("decimal").Decimal("12.00"),
            budget=__import__("decimal").Decimal("10.00"),
            month=__import__("datetime").date(2026, 4, 1),
            reset_date=__import__("datetime").date(2026, 5, 1),
        )
    )
    monkeypatch.setattr("polaris.conversation.orchestrator.get_llm", lambda role: fake)
    response = await run_orchestrator("oi", 99, now=_now())
    assert "12" in response and "10" in response


@pytest.mark.asyncio
async def test_orchestrator_appends_exchange_after_turn(cli_db, monkeypatch, test_group):
    engine, get_session = cli_db
    tool = _make_dummy_tool([Result.from_ok({"x": 1})])
    test_group(lambda ctx: [tool])

    fake = _FakeLLM(
        [
            _ai_with_tool_call("route_to_expenses", {}, "r1"),
            _ai_with_tool_call("dummy_tool", {"description": "rent"}, "t1"),
            _ai_text("All done."),
        ]
    )
    _patch_llm(monkeypatch, fake)
    response = await run_orchestrator("oi", 99, now=_now())

    with get_session() as session:
        row = session.get(ConversationSessionModel, 99)
        assert row is not None
        assert row.recent_exchanges
        last = row.recent_exchanges[-1]
        assert last["user"] == "oi"
        assert last["bot"] == response


@pytest.mark.asyncio
async def test_orchestrator_records_llm_usage(cli_db, monkeypatch, test_group):
    """The wrapper records `llm_usage` per call. Our FakeLLM bypasses the
    real wrapper, so we instead assert the orchestrator calls `get_llm`
    with `role='orchestrator'` for every turn."""
    tool = _make_dummy_tool([Result.from_ok({"x": 1})])
    test_group(lambda ctx: [tool])

    fake = _FakeLLM(
        [
            _ai_with_tool_call("route_to_expenses", {}, "r1"),
            _ai_with_tool_call("dummy_tool", {"description": "rent"}, "t1"),
            _ai_text("ok"),
        ]
    )
    roles: list[str] = []

    def _capture(role: str):
        roles.append(role)
        return fake

    monkeypatch.setattr("polaris.conversation.orchestrator.get_llm", _capture)
    await run_orchestrator("oi", 99, now=_now())
    assert all(r == "orchestrator" for r in roles)
    assert len(roles) >= 2  # turn 1 + turn 2

    # Sanity: llm_usage table exists and is queryable (no rows expected
    # since we mock the LLM bypassing the callback).
    engine, get_session = cli_db
    with get_session() as session:
        count = session.query(LLMUsageModel).count()
        assert count == 0
