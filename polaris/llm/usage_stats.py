from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.models.llm_usage import LLMUsageModel


def _fmt_cost(value: Any) -> str:
    d = Decimal(str(value))
    if d == 0:
        return "0"
    # Strip trailing zeros from the fraction, keep up to 6 decimals
    return format(d.normalize(), "f")


def _parse_month(reference_month: str | None) -> date:
    if reference_month is None:
        now = datetime.now(timezone.utc).date()
        return now.replace(day=1)
    y, m = reference_month.split("-")
    return date(int(y), int(m), 1)


def _next_month(month: date) -> date:
    if month.month == 12:
        return date(month.year + 1, 1, 1)
    return date(month.year, month.month + 1, 1)


def aggregate_for_month(session: Session, reference_month: str | None = None) -> dict[str, Any]:
    month = _parse_month(reference_month)
    end_month = _next_month(month)
    start = datetime(month.year, month.month, 1, tzinfo=timezone.utc)
    end = datetime(end_month.year, end_month.month, 1, tzinfo=timezone.utc)

    base_filter = (
        LLMUsageModel.timestamp >= start,
        LLMUsageModel.timestamp < end,
    )

    totals = session.execute(
        select(
            func.coalesce(func.sum(LLMUsageModel.input_tokens), 0),
            func.coalesce(func.sum(LLMUsageModel.output_tokens), 0),
            func.coalesce(func.sum(LLMUsageModel.cost_estimate), 0),
            func.count(LLMUsageModel.id),
        ).where(*base_filter)
    ).one()
    total_in, total_out, total_cost, call_count = totals

    error_count = session.execute(
        select(func.count(LLMUsageModel.id)).where(*base_filter, LLMUsageModel.error.is_not(None))
    ).scalar_one()

    by_role_rows = session.execute(
        select(
            LLMUsageModel.function_role,
            func.count(LLMUsageModel.id),
            func.coalesce(func.sum(LLMUsageModel.cost_estimate), 0),
        )
        .where(*base_filter)
        .group_by(LLMUsageModel.function_role)
    ).all()
    by_role = {row[0]: {"calls": row[1], "cost": _fmt_cost(row[2])} for row in by_role_rows}

    by_model_rows = session.execute(
        select(
            LLMUsageModel.model,
            func.count(LLMUsageModel.id),
            func.coalesce(func.sum(LLMUsageModel.cost_estimate), 0),
        )
        .where(*base_filter)
        .group_by(LLMUsageModel.model)
    ).all()
    by_model = {row[0]: {"calls": row[1], "cost": _fmt_cost(row[2])} for row in by_model_rows}

    return {
        "reference_month": f"{month.year:04d}-{month.month:02d}",
        "total_input_tokens": int(total_in),
        "total_output_tokens": int(total_out),
        "total_cost_usd": _fmt_cost(total_cost),
        "call_count": int(call_count),
        "error_count": int(error_count),
        "by_role": by_role,
        "by_model": by_model,
    }


def top_roles_by_cost(aggregated: dict, limit: int = 5) -> list[dict]:
    by_role: dict[str, dict] = aggregated.get("by_role") or {}
    entries = [
        {"role": role, "calls": payload["calls"], "cost": payload["cost"]}
        for role, payload in by_role.items()
    ]
    entries.sort(key=lambda e: (-Decimal(str(e["cost"])), e["role"]))
    return entries[:limit]


def recent_errors(
    session: Session,
    limit: int = 20,
    reference_month: str | None = None,
) -> list[dict]:
    stmt = select(
        LLMUsageModel.timestamp,
        LLMUsageModel.function_role,
        LLMUsageModel.provider,
        LLMUsageModel.model,
        LLMUsageModel.error,
    ).where(LLMUsageModel.error.is_not(None))
    if reference_month is not None:
        month = _parse_month(reference_month)
        end_month = _next_month(month)
        start = datetime(month.year, month.month, 1, tzinfo=timezone.utc)
        end = datetime(end_month.year, end_month.month, 1, tzinfo=timezone.utc)
        stmt = stmt.where(LLMUsageModel.timestamp >= start, LLMUsageModel.timestamp < end)
    stmt = stmt.order_by(LLMUsageModel.timestamp.desc()).limit(limit)
    result: list[dict] = []
    for ts, role, provider, model, error in session.execute(stmt).all():
        msg = error or ""
        if len(msg) > 200:
            msg = msg[:200] + "..."
        prov = provider.value if hasattr(provider, "value") else str(provider)
        ts_str = ts.isoformat() if ts else ""
        result.append(
            {
                "timestamp": ts_str,
                "function_role": role,
                "provider": prov,
                "model": model,
                "error": msg,
            }
        )
    return result
