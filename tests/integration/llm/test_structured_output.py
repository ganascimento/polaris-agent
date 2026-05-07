import io
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from polaris.infra.llm import (
    BudgetExceededError,
    StructuredOutputError,
    astructured_output,
    structured_output,
)


class _AgentReply(BaseModel):
    stance: str = Field(..., pattern="^(favorable|against|conditional|need_info)$")
    confidence: str = Field(..., pattern="^(low|medium|high)$")


def _ve() -> ValidationError:
    try:
        _AgentReply(stance="bad", confidence="bad")
    except ValidationError as e:
        return e
    raise AssertionError("did not raise")  # pragma: no cover


def _make_chat(invoke_side_effect):
    runnable = MagicMock()
    runnable.invoke = MagicMock(side_effect=invoke_side_effect)
    runnable.ainvoke = AsyncMock(side_effect=invoke_side_effect)
    chat = MagicMock()
    chat.with_structured_output = MagicMock(return_value=runnable)
    return chat, runnable


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


@pytest.fixture()
def messages():
    return [SystemMessage(content="sys"), HumanMessage(content="hi")]


def test_structured_output_success_first_try(messages):
    valid = _AgentReply(stance="favorable", confidence="high")
    chat, runnable = _make_chat([valid])
    result = structured_output(chat, _AgentReply, messages)
    assert result == valid
    assert runnable.invoke.call_count == 1


def test_structured_output_success_on_retry(messages):
    valid = _AgentReply(stance="conditional", confidence="medium")
    chat, runnable = _make_chat([_ve(), valid])
    result = structured_output(chat, _AgentReply, messages)
    assert result == valid
    assert runnable.invoke.call_count == 2


def test_structured_output_success_after_two_retries(messages, log_sink):
    valid = _AgentReply(stance="favorable", confidence="low")
    chat, runnable = _make_chat([_ve(), _ve(), valid])
    result = structured_output(chat, _AgentReply, messages)
    assert result == valid
    assert runnable.invoke.call_count == 3
    assert log_sink.getvalue().count("validation failed") == 2


def test_structured_output_all_retries_fail_raises(messages, log_sink):
    chat, runnable = _make_chat([_ve(), _ve(), _ve()])
    with pytest.raises(StructuredOutputError) as exc:
        structured_output(chat, _AgentReply, messages)
    assert exc.value.attempts == 3
    assert isinstance(exc.value.last_error, ValidationError)
    assert exc.value.schema is _AgentReply
    assert "exhausted retries" in log_sink.getvalue()


def test_structured_output_handles_output_parser_exception(messages):
    valid = _AgentReply(stance="favorable", confidence="high")
    chat, runnable = _make_chat([OutputParserException("invalid json"), valid])
    result = structured_output(chat, _AgentReply, messages)
    assert result == valid
    assert runnable.invoke.call_count == 2


def test_structured_output_propagates_other_exceptions(messages):
    chat, runnable = _make_chat([httpx.NetworkError("dns")])
    with pytest.raises(httpx.NetworkError):
        structured_output(chat, _AgentReply, messages)
    assert runnable.invoke.call_count == 1


def test_structured_output_propagates_budget_exceeded(messages):
    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    chat, runnable = _make_chat([err])
    with pytest.raises(BudgetExceededError):
        structured_output(chat, _AgentReply, messages)
    assert runnable.invoke.call_count == 1


def test_structured_output_max_retries_zero(messages):
    chat, runnable = _make_chat([_ve()])
    with pytest.raises(StructuredOutputError) as exc:
        structured_output(chat, _AgentReply, messages, max_retries=0)
    assert exc.value.attempts == 1
    assert runnable.invoke.call_count == 1


def test_structured_output_max_retries_negative_raises(messages):
    chat, _ = _make_chat([])
    with pytest.raises(ValueError, match="max_retries"):
        structured_output(chat, _AgentReply, messages, max_retries=-1)


def test_structured_output_invalid_schema_raises():
    class NotPydantic:
        pass

    chat, _ = _make_chat([])
    with pytest.raises(TypeError, match="BaseModel"):
        structured_output(chat, NotPydantic, [HumanMessage(content="x")])


def test_structured_output_empty_messages_raises():
    chat, _ = _make_chat([])
    with pytest.raises(ValueError, match="empty"):
        structured_output(chat, _AgentReply, [])


def test_retry_messages_include_validation_error(messages):
    valid = _AgentReply(stance="favorable", confidence="high")
    chat, runnable = _make_chat([_ve(), valid])
    structured_output(chat, _AgentReply, messages)
    second_call_args = runnable.invoke.call_args_list[1].args[0]
    assert len(second_call_args) > len(messages)
    extra = second_call_args[-1]
    assert "Previous response failed validation" in extra.content


def test_retry_messages_truncate_long_error(messages):
    # OutputParserException with long text exercises the same truncation path.
    long_msg = "x" * 5000
    valid = _AgentReply(stance="favorable", confidence="high")
    chat, runnable = _make_chat([OutputParserException(long_msg), valid])
    structured_output(chat, _AgentReply, messages)
    second = runnable.invoke.call_args_list[1].args[0]
    extra = second[-1]
    assert "..." in extra.content
    assert len([c for c in extra.content if c == "x"]) <= 1001


def test_with_structured_output_called_once_for_all_attempts(messages):
    valid = _AgentReply(stance="favorable", confidence="high")
    chat, runnable = _make_chat([_ve(), _ve(), valid])
    structured_output(chat, _AgentReply, messages)
    assert chat.with_structured_output.call_count == 1


@pytest.mark.asyncio
async def test_async_structured_output_success_first_try(messages):
    valid = _AgentReply(stance="favorable", confidence="high")
    chat, runnable = _make_chat([valid])
    result = await astructured_output(chat, _AgentReply, messages)
    assert result == valid
    assert runnable.ainvoke.call_count == 1


@pytest.mark.asyncio
async def test_async_structured_output_success_on_retry(messages):
    valid = _AgentReply(stance="favorable", confidence="medium")
    chat, runnable = _make_chat([_ve(), valid])
    result = await astructured_output(chat, _AgentReply, messages)
    assert result == valid
    assert runnable.ainvoke.call_count == 2


@pytest.mark.asyncio
async def test_async_structured_output_exhausted_raises(messages):
    chat, runnable = _make_chat([_ve(), _ve(), _ve()])
    with pytest.raises(StructuredOutputError):
        await astructured_output(chat, _AgentReply, messages)
    assert runnable.ainvoke.call_count == 3
