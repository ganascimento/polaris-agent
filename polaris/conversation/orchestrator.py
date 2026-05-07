import json
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import BaseModel, ValidationError

import polaris.tools as _tool_modules  # noqa: F401  (side effect: register tool groups)
from polaris.conversation._orchestrator_helpers import (
    build_classifier_system_prompt,
    build_dynamic_system_suffix,
    build_static_system_prompt,
    render_budget_exceeded,
    render_tool_failed,
)
from polaris.conversation.domain.conversation_session import Exchange
from polaris.conversation.service import ConversationSessionService
from polaris.conversation.tool_group_cache import (
    VALID_TOOL_GROUPS,
    get_cached_group,
    set_cached_group,
)
from polaris.db import engine as _engine_module
from polaris.db.enums import ConversationState
from polaris.i18n.service import LocaleConfigService
from polaris.i18n.translator import t
from polaris.llm.budget import BudgetExceededError
from polaris.llm.cache import cache_kwargs, cached_text_blocks
from polaris.llm.factory import get_active_provider, get_llm
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import TOOL_GROUPS, ToolContext, get_group

MAX_RETRIES_PER_TOOL = 3
_AFFIRMATIVE = {"sim", "yes", "y", "s", "ok", "claro", "sí", "si"}
_NEGATIVE = {"não", "nao", "no", "n", "cancela", "cancel", "cancelar"}


class OrchestratorError(Exception):
    pass


class TooManyToolErrorsError(OrchestratorError):
    def __init__(self, tool_name: str, code: str, message: str) -> None:
        super().__init__(f"too many failures for tool {tool_name!r}: {code} {message}")
        self.tool_name = tool_name
        self.code = code
        self.message = message


class BudgetExceededInOrchestratorError(OrchestratorError):
    pass


class _RouteArgs(BaseModel):
    pass


def _build_route_tool(group_name: str, description: str) -> StructuredTool:
    def _route() -> dict:
        return {"ok": True, "data": {"group": group_name}}

    return StructuredTool.from_function(
        name=f"route_to_{group_name}",
        description=description,
        func=_route,
        args_schema=_RouteArgs,
    )


def build_meta_tools() -> list[StructuredTool]:
    return [
        _build_route_tool(g.name, g.meta_tool_description)
        for g in sorted(TOOL_GROUPS.values(), key=lambda x: x.name)
    ]


async def run_orchestrator(
    message: str,
    telegram_user_id: int,
    *,
    now: datetime | None = None,
) -> str:
    effective_now = now or datetime.now(UTC)
    locale = LocaleConfigService.current_static()
    try:
        with _engine_module.get_session() as session:
            try:
                service = ConversationSessionService(session)
                recent = service.find_active_recent_exchanges(telegram_user_id, now=effective_now)
                active_state = service.find_active_state(telegram_user_id, now=effective_now)
                if (
                    active_state is not None
                    and active_state.state == ConversationState.awaiting_confirmation
                    and active_state.state_payload
                    and active_state.state_payload.get("kind") == "audio_confirmation"
                ):
                    audio_payload = active_state.state_payload or {}
                    audio_outcome = _interpret_audio_confirmation(message)
                    if audio_outcome == "yes":
                        message = audio_payload.get("transcript", "") or message
                        service.reset_to_idle(telegram_user_id, now=effective_now)
                        # Commit before any LLM call so the SQLite write lock is
                        # released — otherwise the usage callback (thread pool)
                        # races against this transaction and times out at
                        # busy_timeout. WAL allows readers but only one writer.
                        session.commit()
                        active_state = None
                    elif audio_outcome == "no":
                        service.reset_to_idle(telegram_user_id, now=effective_now)
                        response = t("bot.audio_canceled", locale=locale)
                        service.append_exchange(
                            telegram_user_id, user=message, bot=response, now=effective_now
                        )
                        session.commit()
                        return response
                    else:
                        response = t("bot.confirm_yes_or_no", locale=locale)
                        service.append_exchange(
                            telegram_user_id, user=message, bot=response, now=effective_now
                        )
                        session.commit()
                        return response

                if (
                    active_state is not None
                    and active_state.state == ConversationState.awaiting_confirmation
                    and active_state.state_payload
                    and active_state.state_payload.get("kind") == "tool_confirmation"
                ):
                    response = await _resume_confirmation(
                        service,
                        telegram_user_id,
                        active_state,
                        message,
                        locale,
                        recent,
                        effective_now,
                    )
                else:
                    cached = get_cached_group(service, telegram_user_id, now=effective_now)
                    if cached is None:
                        classified = await _classify_group(
                            message, locale, recent, effective_now
                        )
                        if classified is not None:
                            cached = classified
                            set_cached_group(
                                service, telegram_user_id, cached, now=effective_now
                            )
                            # Release the SQLite write lock before _execute_in_group
                            # runs the (potentially long) tool-using LLM loop, so the
                            # usage callback (thread pool) can persist its row.
                            session.commit()
                        else:
                            # Fallback: run this turn in `system` but DO NOT cache,
                            # so the next turn re-classifies instead of being pinned
                            # to system for the whole TTL window.
                            cached = "system"
                    response = await _execute_in_group(
                        cached,
                        service,
                        telegram_user_id,
                        message,
                        locale,
                        recent,
                        effective_now,
                    )
                service.append_exchange(
                    telegram_user_id, user=message, bot=response, now=effective_now
                )
                session.commit()
                return response
            except BudgetExceededError as exc:
                session.rollback()
                logger.warning("orchestrator: budget exceeded: {}", exc)
                return render_budget_exceeded(str(exc.current_spend), str(exc.budget), locale)
            except TooManyToolErrorsError as exc:
                session.rollback()
                logger.warning("orchestrator: tool retries exhausted: {}", exc)
                return render_tool_failed(exc.tool_name, exc.code, exc.message, locale)
            except Exception:
                session.rollback()
                raise
    except BudgetExceededError:
        return render_budget_exceeded("?", "?", locale)
    except TooManyToolErrorsError as exc:
        return render_tool_failed(exc.tool_name, exc.code, exc.message, locale)
    except Exception:
        logger.exception("orchestrator: unexpected failure for uid={}", telegram_user_id)
        return t("bot.internal_error", locale=locale)


async def _classify_group(
    message: str, locale: str, recent: list[Exchange], now: datetime
) -> str | None:
    """Returns the classified tool group, or None when classification failed.
    The caller MUST treat None as an ephemeral fallback (run this turn in
    `system` without caching) — caching the fallback would pin the user to
    `system` for the entire TTL window after a single transient failure."""
    meta_tools = build_meta_tools()
    llm = get_llm("orchestrator").bind_tools(meta_tools)
    result = await llm.ainvoke(
        [
            SystemMessage(content=build_classifier_system_prompt(recent, now=now)),
            HumanMessage(content=message),
        ]
    )
    tool_calls = getattr(result, "tool_calls", None) or []
    for call in tool_calls:
        name = call.get("name") if isinstance(call, dict) else getattr(call, "name", "")
        if name and name.startswith("route_to_"):
            chosen = name.removeprefix("route_to_")
            if chosen in VALID_TOOL_GROUPS:
                return chosen
            logger.warning("orchestrator: unknown route group {}", chosen)
    logger.warning(
        "orchestrator: classification produced no route_to_* tool call; "
        "running this turn in system without caching"
    )
    return None


async def _execute_in_group(
    group_name: str,
    service: ConversationSessionService,
    telegram_user_id: int,
    message: str,
    locale: str,
    recent: list[Exchange],
    now: datetime,
) -> str:
    group = get_group(group_name)
    if group is None:
        logger.warning("orchestrator: unknown group {}", group_name)
        return t("bot.group_not_implemented", locale=locale, group=group_name)

    context = ToolContext(telegram_user_id=telegram_user_id, locale=locale, now=now)
    tools = group.get_tools(context)
    if not tools:
        return t("bot.group_not_implemented", locale=locale, group=group_name)

    by_name: dict[str, Any] = {}
    for tool in tools:
        name = getattr(tool, "name", None)
        if name:
            by_name[name] = tool

    provider = get_active_provider()
    system_content = cached_text_blocks(
        build_static_system_prompt(locale),
        build_dynamic_system_suffix(recent, now=now),
        provider=provider,
    )
    messages: list[Any] = [
        SystemMessage(content=system_content),
        HumanMessage(content=message),
    ]
    retry_counts: dict[str, int] = {}
    invoke_kwargs = cache_kwargs(provider)
    llm = get_llm("orchestrator").bind_tools(tools)

    while True:
        ai_msg: AIMessage = await llm.ainvoke(messages, **invoke_kwargs)
        messages.append(ai_msg)
        tool_calls = getattr(ai_msg, "tool_calls", None) or []
        if not tool_calls:
            content = ai_msg.content
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "") if isinstance(part, dict) else str(part)
                    for part in content
                )
            return str(content or "")

        for call in tool_calls:
            call_name = call.get("name") if isinstance(call, dict) else getattr(call, "name", "")
            call_args = (
                call.get("args", {}) if isinstance(call, dict) else getattr(call, "args", {})
            ) or {}
            call_id = call.get("id") if isinstance(call, dict) else getattr(call, "id", None)
            tool = by_name.get(call_name)
            if tool is None:
                envelope = Result.from_fail(
                    ResultCode.not_found, f"tool {call_name!r} not registered"
                )
                messages.append(
                    ToolMessage(
                        content=json.dumps(envelope.to_dict()),
                        tool_call_id=call_id or "",
                    )
                )
                continue

            try:
                tool_result = _invoke_tool(tool, call_args)
            except ValidationError as exc:
                logger.warning("orchestrator: tool {} args rejected: {}", call_name, exc)
                first = exc.errors()[0] if exc.errors() else {"msg": "validation failed"}
                tool_result = Result.from_fail(
                    ResultCode.invalid_args,
                    f"invalid arguments: {first.get('msg', 'validation failed')}",
                    retry_hint="check the tool schema and retry",
                )
            except Exception as exc:
                logger.exception("orchestrator: tool {} failed", call_name)
                tool_result = Result.from_fail(ResultCode.internal, str(exc))
            if isinstance(tool_result, Result):
                envelope_dict = tool_result.to_dict()
            else:
                envelope_dict = {"ok": True, "data": _coerce_data(tool_result)}
                tool_result = Result.from_ok(envelope_dict["data"])

            if (
                not tool_result.ok
                and tool_result.error is not None
                and tool_result.error.code == ResultCode.permission_denied
            ):
                payload = {
                    "kind": "tool_confirmation",
                    "tool": call_name,
                    "args": call_args,
                    "description": tool_result.error.message,
                }
                service.set_state(
                    telegram_user_id,
                    state=ConversationState.awaiting_confirmation,
                    payload=payload,
                    now=now,
                )
                return t(
                    "bot.confirm_tool",
                    locale=locale,
                    description=tool_result.error.message,
                )

            if tool_result.ok and call_name == "evaluate_purchase":
                data = envelope_dict.get("data") or {}
                formatted_response = data.get("formatted_response")
                if data.get("status") == "completed" and formatted_response:
                    return str(formatted_response)

            messages.append(
                ToolMessage(
                    content=json.dumps(envelope_dict),
                    tool_call_id=call_id or "",
                )
            )

            if not tool_result.ok and tool_result.error is not None:
                count = retry_counts.get(call_name, 0) + 1
                retry_counts[call_name] = count
                if count >= MAX_RETRIES_PER_TOOL:
                    raise TooManyToolErrorsError(
                        call_name,
                        tool_result.error.code.value,
                        tool_result.error.message,
                    )


def _invoke_tool(tool: Any, args: dict[str, Any]) -> Any:
    invoke = getattr(tool, "invoke", None)
    if invoke is not None:
        return invoke(args)
    func = getattr(tool, "func", None)
    if func is not None:
        return func(**args)
    raise RuntimeError(f"tool {tool!r} has no invoke or func")


def _coerce_data(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return {"value": value}


def _interpret_audio_confirmation(message: str) -> str:
    normalized = (message or "").strip().lower()
    if normalized in _AFFIRMATIVE:
        return "yes"
    if normalized in _NEGATIVE:
        return "no"
    return "ambiguous"


async def _resume_confirmation(
    service: ConversationSessionService,
    telegram_user_id: int,
    active_state: Any,
    message: str,
    locale: str,
    recent: list[Exchange],
    now: datetime,
) -> str:
    normalized = (message or "").strip().lower()
    payload = active_state.state_payload or {}
    if normalized in _AFFIRMATIVE:
        tool_name = payload.get("tool")
        original_args = payload.get("args") or {}
        tool, _group_name = _find_tool_by_name(tool_name, telegram_user_id, locale, now)
        if tool is None:
            service.reset_to_idle(telegram_user_id, now=now)
            return render_tool_failed(tool_name or "?", "not_found", "tool not registered", locale)
        merged_args = {**original_args, "confirm": True}
        try:
            tool_result = _invoke_tool(tool, merged_args)
        except Exception as exc:
            logger.exception("orchestrator: tool re-invocation failed")
            service.reset_to_idle(telegram_user_id, now=now)
            return render_tool_failed(tool_name, "internal", str(exc), locale)
        service.reset_to_idle(telegram_user_id, now=now)
        if isinstance(tool_result, Result):
            if tool_result.ok:
                data = tool_result.data or {}
                if "message" in data and isinstance(data["message"], str):
                    return data["message"]
                return t(
                    "bot.tool_succeeded",
                    locale=locale,
                    description=payload.get("description", ""),
                )
            error = tool_result.error
            return render_tool_failed(
                tool_name,
                error.code.value if error else "internal",
                error.message if error else "?",
                locale,
            )
        return str(tool_result)
    if normalized in _NEGATIVE:
        service.reset_to_idle(telegram_user_id, now=now)
        return t("bot.tool_cancelled", locale=locale)
    return t("bot.confirm_yes_or_no", locale=locale)


def _find_tool_by_name(
    tool_name: str | None,
    telegram_user_id: int,
    locale: str,
    now: datetime,
) -> tuple[Any | None, str | None]:
    if not tool_name:
        return None, None
    context = ToolContext(telegram_user_id=telegram_user_id, locale=locale, now=now)
    for group_name, group in TOOL_GROUPS.items():
        for tool in group.get_tools(context):
            if getattr(tool, "name", None) == tool_name:
                return tool, group_name
    return None, None
