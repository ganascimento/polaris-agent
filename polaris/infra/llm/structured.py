from collections.abc import Sequence

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.runnables import Runnable
from loguru import logger
from pydantic import BaseModel, ValidationError

_MAX_ERROR_LEN = 600


class StructuredOutputError(Exception):
    def __init__(
        self,
        message: str,
        *,
        attempts: int,
        last_error: Exception | None,
        schema: type[BaseModel],
    ) -> None:
        super().__init__(message)
        self.attempts = attempts
        self.last_error = last_error
        self.schema = schema


def _validate_inputs(
    schema: type[BaseModel], messages: Sequence[BaseMessage], max_retries: int
) -> None:
    if not isinstance(schema, type) or not issubclass(schema, BaseModel):
        raise TypeError("schema must be a pydantic BaseModel subclass")
    if not messages:
        raise ValueError("messages must not be empty")
    if max_retries < 0:
        raise ValueError("max_retries must be non-negative")


def _truncate(text: str, limit: int = _MAX_ERROR_LEN) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "..."


def _build_retry_messages(
    original: Sequence[BaseMessage],
    attempt_number: int,
    total_attempts: int,
    exc: Exception,
) -> list[BaseMessage]:
    error_text = _truncate(str(exc))
    retry_text = (
        f"Previous response failed validation:\n{error_text}\n\n"
        f"Return schema-valid output only. Retry {attempt_number}/{total_attempts}."
    )
    return [*original, HumanMessage(content=retry_text)]


_RETRY_EXCS = (ValidationError, OutputParserException)


def structured_output(
    chat: Runnable,
    schema: type[BaseModel],
    messages: Sequence[BaseMessage],
    *,
    max_retries: int = 2,
    invoke_kwargs: dict | None = None,
) -> BaseModel:
    """`invoke_kwargs` is bound onto the structured-output runnable so that
    extra request fields (e.g. Anthropic `cache_control`) survive the
    `with_structured_output(...)` rewrap and reach the underlying chat call."""
    _validate_inputs(schema, messages, max_retries)
    runnable = chat.with_structured_output(schema)
    if invoke_kwargs:
        runnable = runnable.bind(**invoke_kwargs)
    total = max_retries + 1
    last_error: Exception | None = None
    current = list(messages)
    for attempt in range(total):
        try:
            return runnable.invoke(current)
        except _RETRY_EXCS as exc:
            last_error = exc
            logger.warning(
                "structured output validation failed (attempt {}/{}): {}",
                attempt + 1,
                total,
                exc,
            )
            if attempt + 1 < total:
                current = _build_retry_messages(messages, attempt + 2, total, exc)
    logger.error(
        "structured output exhausted retries for schema {}: {}",
        schema.__name__,
        last_error,
    )
    raise StructuredOutputError(
        f"structured output failed after {total} attempts",
        attempts=total,
        last_error=last_error,
        schema=schema,
    ) from last_error


async def astructured_output(
    chat: Runnable,
    schema: type[BaseModel],
    messages: Sequence[BaseMessage],
    *,
    max_retries: int = 2,
    invoke_kwargs: dict | None = None,
) -> BaseModel:
    _validate_inputs(schema, messages, max_retries)
    runnable = chat.with_structured_output(schema)
    if invoke_kwargs:
        runnable = runnable.bind(**invoke_kwargs)
    total = max_retries + 1
    last_error: Exception | None = None
    current = list(messages)
    for attempt in range(total):
        try:
            return await runnable.ainvoke(current)
        except _RETRY_EXCS as exc:
            last_error = exc
            logger.warning(
                "structured output validation failed (attempt {}/{}): {}",
                attempt + 1,
                total,
                exc,
            )
            if attempt + 1 < total:
                current = _build_retry_messages(messages, attempt + 2, total, exc)
    logger.error(
        "structured output exhausted retries for schema {}: {}",
        schema.__name__,
        last_error,
    )
    raise StructuredOutputError(
        f"structured output failed after {total} attempts",
        attempts=total,
        last_error=last_error,
        schema=schema,
    ) from last_error
