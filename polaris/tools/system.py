from collections.abc import Callable

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import BaseModel, ValidationError

from polaris.db import engine as _engine_module
from polaris.i18n.service import LocaleConfigService
from polaris.llm.budget import get_budget_gate
from polaris.llm.repository import LLMConfigRepository
from polaris.llm.usage_stats import aggregate_for_month
from polaris.market.domain.catalog import KNOWN_KEYS
from polaris.market.domain.exceptions import (
    InvalidMarketRateValueError,
    UnknownMarketRateError,
)
from polaris.market.service import MarketRateService
from polaris.tools._schemas.market import GetMarketRatesInput, UpdateMarketRateInput
from polaris.tools._schemas.system import (
    GetLlmConfigInput,
    GetLlmStatsInput,
    GetLocaleInput,
    GetSystemStatusInput,
    SetLocaleInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = "locale, LLM config, market rates, system status, costs"


def _known_keys_hint() -> str:
    return ", ".join(sorted(KNOWN_KEYS))


def _get_market_rates(_args: GetMarketRatesInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            rates = MarketRateService(session).list_all()
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "rates": [
                {
                    "key": r.key,
                    "value": str(r.value),
                    "unit": r.unit,
                    "updated_at": r.updated_at.isoformat(),
                }
                for r in rates
            ]
        }
    )


def _update_market_rate(args: UpdateMarketRateInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            rate = MarketRateService(session).update_rate(args.key, args.value)
            session.commit()
        except UnknownMarketRateError:
            session.rollback()
            return Result.from_fail(
                ResultCode.not_found,
                f"Unknown market rate key: {args.key}",
                retry_hint=f"Use one of: {_known_keys_hint()}",
            )
        except InvalidMarketRateValueError:
            session.rollback()
            return Result.from_fail(
                ResultCode.invalid_args,
                "value must be positive",
            )
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "key": rate.key,
            "value": str(rate.value),
            "unit": rate.unit,
            "updated_at": rate.updated_at.isoformat(),
        }
    )


def _api_key_status(api_key: str | None) -> str:
    if not api_key:
        return "missing"
    return "set"


def _get_locale(_args: GetLocaleInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            config = LocaleConfigService(session).load_or_default()
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"locale": config.locale})


def _set_locale(args: SetLocaleInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            LocaleConfigService(session).set(args.locale)
            session.commit()
        except ValueError as exc:
            session.rollback()
            return Result.from_fail(
                ResultCode.invalid_args,
                str(exc),
                retry_hint="use 'pt-BR' or 'en-US'",
            )
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"locale": args.locale})


def _get_llm_config(_args: GetLlmConfigInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            config = LLMConfigRepository(session).load()
            session.commit()
        except Exception:
            session.rollback()
            raise
    if config is None:
        return Result.from_ok({"provider": None, "model": None, "api_key_status": "missing"})
    return Result.from_ok(
        {
            "provider": config.provider.value,
            "model": config.model,
            "api_key_status": _api_key_status(config.api_key),
        }
    )


def _get_llm_stats(args: GetLlmStatsInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            stats = aggregate_for_month(session, args.reference_month)
            session.commit()
        except Exception:
            session.rollback()
            raise
    snap = get_budget_gate().snapshot()
    spent = snap.current_spend
    budget = snap.budget
    pct = float((spent / budget) * 100) if budget > 0 else 0.0
    stats["budget"] = {
        "spent_usd": str(spent),
        "budget_usd": str(budget),
        "pct_used": round(pct, 2),
        "month": snap.month.isoformat(),
    }
    return Result.from_ok(stats)


def _get_system_status(_args: GetSystemStatusInput) -> Result:
    from datetime import UTC, datetime

    with _engine_module.get_session() as session:
        try:
            llm_config = LLMConfigRepository(session).load()
            locale = LocaleConfigService(session).load_or_default().locale
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "now": datetime.now(UTC).isoformat(),
            "locale": locale,
            "llm_provider": llm_config.provider.value if llm_config else None,
            "llm_model": llm_config.model if llm_config else None,
        }
    )


def _wrap(handler: Callable, model: type[BaseModel], name: str) -> Callable:
    def _wrapped(**kwargs) -> Result:
        try:
            args = model(**kwargs)
        except ValidationError as exc:
            logger.warning("tool {} input rejected by pydantic: {}", name, exc)
            first = exc.errors()[0] if exc.errors() else {"msg": "validation failed"}
            return Result.from_fail(
                ResultCode.invalid_args,
                f"invalid arguments: {first.get('msg', 'validation failed')}",
                retry_hint="check the schema and retry",
            )
        return handler(args)

    _wrapped.__name__ = name
    return _wrapped


_TOOL_DEFS: list[tuple[str, str, Callable, type[BaseModel]]] = [
    (
        "get_locale",
        "Return the current user-facing locale ('pt-BR' or 'en-US').",
        _get_locale,
        GetLocaleInput,
    ),
    (
        "set_locale",
        "Set the user-facing locale. Accepts 'pt-BR' or 'en-US'.",
        _set_locale,
        SetLocaleInput,
    ),
    (
        "get_llm_config",
        (
            "Return the active LLM provider and model. The api_key is never "
            "exposed; only api_key_status ('set' or 'missing')."
        ),
        _get_llm_config,
        GetLlmConfigInput,
    ),
    (
        "get_llm_stats",
        (
            "Aggregate LLM usage and cost for a month. Default: current month. "
            "Optional reference_month=YYYY-MM. Includes per-role and per-model "
            "breakdown plus monthly budget snapshot."
        ),
        _get_llm_stats,
        GetLlmStatsInput,
    ),
    (
        "get_market_rates",
        (
            "List all market rates (CDI, Selic, inflation, user benchmark) "
            "with values, units, and last update."
        ),
        _get_market_rates,
        GetMarketRatesInput,
    ),
    (
        "update_market_rate",
        (
            "Update a single market rate by key (e.g., 'cdi_yearly'). "
            "Value must be positive. Used by the Investments agent in debate."
        ),
        _update_market_rate,
        UpdateMarketRateInput,
    ),
    (
        "get_system_status",
        "Return system health summary: current time, locale, LLM provider/model.",
        _get_system_status,
        GetSystemStatusInput,
    ),
]


def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
    _ = context
    return [
        StructuredTool.from_function(
            name=name,
            description=desc,
            func=_wrap(handler, schema, name),
            args_schema=schema,
        )
        for name, desc, handler, schema in _TOOL_DEFS
    ]


register_group(
    ToolGroup(
        name="system",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
