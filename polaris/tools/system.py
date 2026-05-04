from collections.abc import Callable

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import BaseModel, ValidationError

from polaris.db import engine as _engine_module
from polaris.market.domain.catalog import KNOWN_KEYS
from polaris.market.domain.exceptions import (
    InvalidMarketRateValueError,
    UnknownMarketRateError,
)
from polaris.market.service import MarketRateService
from polaris.tools._schemas.market import GetMarketRatesInput, UpdateMarketRateInput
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
