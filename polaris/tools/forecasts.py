from decimal import Decimal

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import ValidationError

from polaris.db import engine as _engine_module
from polaris.forecasts.service import ForecastsService
from polaris.tools._schemas.forecasts import (
    CompareMonthsInput,
    ForecastCardFreedInput,
    ForecastMonthCloseInput,
    GetActiveCommitmentsInput,
    GetPatternInsightsInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = (
    "forecasts and pattern insights — projected balance, card-freed schedule, "
    "spending patterns, monthly comparisons"
)


def _decimal(d: Decimal) -> str:
    return str(d)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _forecast_month_close(args: ForecastMonthCloseInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ForecastsService(session)
            out = service.forecast_month_close(reference_date=args.reference_date)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "reference_date": out.reference_date.isoformat(),
            "reference_month": out.reference_month,
            "current_balance": _decimal(out.current_balance),
            "outflows_remaining": _decimal(out.outflows_remaining),
            "expected_card_payments": _decimal(out.expected_card_payments),
            "projected_balance_eom": _decimal(out.projected_balance_eom),
            "open_fixed_expenses_count": out.open_fixed_expenses_count,
        }
    )


def _forecast_card_freed(args: ForecastCardFreedInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ForecastsService(session)
            out = service.forecast_card_freed(horizon_months=args.horizon_months)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "by_month": {m: _decimal(v) for m, v in out.by_month.items()},
            "total_freed": _decimal(out.total_freed),
            "horizon_months": out.horizon_months,
        }
    )


def _get_active_commitments(args: GetActiveCommitmentsInput) -> Result:
    _ = args
    from datetime import UTC, datetime

    today = datetime.now(UTC).date()
    with _engine_module.get_session() as session:
        try:
            service = ForecastsService(session)
            commitments = service.list_active_commitments(today=today)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"commitments": commitments})


def _compare_months(args: CompareMonthsInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ForecastsService(session)
            report = service.compare_months_report(reference_months=args.reference_months)
            session.commit()
        except Exception:
            session.rollback()
            raise
    months = {
        m: {
            "total_outflows": _decimal(s.total_outflows),
            "by_category": {k: _decimal(v) for k, v in s.by_category.items()},
        }
        for m, s in report.months.items()
    }
    deltas = {
        k: {
            "total_delta": _decimal(d.total_delta),
            "total_delta_pct": _decimal(d.total_delta_pct),
        }
        for k, d in report.deltas.items()
    }
    return Result.from_ok({"months": months, "deltas": deltas})


def _get_pattern_insights(args: GetPatternInsightsInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ForecastsService(session)
            insights = service.detect_patterns_report(reference_month=args.reference_month)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "reference_month": args.reference_month,
            "insights": [
                {
                    "type": i.type,
                    "category": i.category,
                    "current": _decimal(i.current) if i.current is not None else None,
                    "mean_3m": _decimal(i.mean_3m) if i.mean_3m is not None else None,
                    "delta_pct": (_decimal(i.delta_pct) if i.delta_pct is not None else None),
                    "extra": i.extra,
                }
                for i in insights
            ],
        }
    )


# ---------------------------------------------------------------------------
# Wrapping + registration
# ---------------------------------------------------------------------------


def _wrap(handler, model, name: str):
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


_TOOL_DEFS: list[tuple[str, str, callable, type]] = [
    (
        "forecast_month_close",
        (
            "Projected balance at end of month: current bank balance minus open "
            "fixed-expense entries and draft invoices due in the remaining month."
        ),
        _forecast_month_close,
        ForecastMonthCloseInput,
    ),
    (
        "forecast_card_freed",
        (
            "How much credit-card spend is freed in each of the next horizon_months "
            "as installment purchases finish."
        ),
        _forecast_card_freed,
        ForecastCardFreedInput,
    ),
    (
        "get_active_commitments",
        "List long-term commitments with active templates and remaining installments.",
        _get_active_commitments,
        GetActiveCommitmentsInput,
    ),
    (
        "compare_months",
        (
            "Compare outflows across 2-12 months: total per month, category breakdown, "
            "sequential deltas (absolute and percentage)."
        ),
        _compare_months,
        CompareMonthsInput,
    ),
    (
        "get_pattern_insights",
        (
            "Detect spending patterns vs the prior 3 months: category overage, "
            "end-of-month concentration, sustained increase."
        ),
        _get_pattern_insights,
        GetPatternInsightsInput,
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
        name="forecasts",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
