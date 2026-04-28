from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from loguru import logger
from sqlalchemy import func, select

from polaris.config import get_settings
from polaris.db.engine import get_session
from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.llm.pricing import cost_estimate

_TTL = timedelta(hours=1)


class BudgetExceededError(Exception):
    def __init__(
        self,
        *,
        current_spend: Decimal,
        budget: Decimal,
        month: date,
        reset_date: date,
    ) -> None:
        super().__init__(
            f"LLM monthly budget exceeded: spend={current_spend} > budget={budget} "
            f"(month={month.isoformat()}, resets={reset_date.isoformat()})"
        )
        self.current_spend = current_spend
        self.budget = budget
        self.month = month
        self.reset_date = reset_date


@dataclass(frozen=True)
class BudgetSnapshot:
    current_spend: Decimal
    budget: Decimal
    month: date
    cache_age_seconds: int


def _current_month() -> date:
    return datetime.now(timezone.utc).date().replace(day=1)


def _start_of_next_month(month: date) -> date:
    if month.month == 12:
        return date(month.year + 1, 1, 1)
    return date(month.year, month.month + 1, 1)


class BudgetGate:
    def __init__(self) -> None:
        self._spend: Decimal = Decimal("0")
        self._month: date | None = None
        self._loaded_at: datetime | None = None

    def check_or_raise(self) -> None:
        settings = get_settings()
        budget = Decimal(settings.llm_monthly_budget_usd)
        if budget == Decimal("0"):
            return
        self.refresh_if_stale()
        if self._spend > budget:
            month = self._month or _current_month()
            raise BudgetExceededError(
                current_spend=self._spend,
                budget=budget,
                month=month,
                reset_date=_start_of_next_month(month),
            )

    def refresh_if_stale(self) -> None:
        """Refresh the cached spend from DB when stale (TTL expired, month rolled over,
        or cold start). Public so callers (e.g. CLI `config show`) can warm the cache
        without triggering a budget check."""
        self._refresh_if_stale()

    def record(self, cost: Decimal) -> None:
        if cost < Decimal("0"):
            raise ValueError("cost must be non-negative")
        # Single-process / single-user: increment without lock.
        self._spend += cost

    def current_spend(self) -> Decimal:
        return self._spend

    def snapshot(self) -> BudgetSnapshot:
        # Refresh on read so callers don't see stale 0-spend snapshots in cold start.
        self.refresh_if_stale()
        settings = get_settings()
        if self._loaded_at:
            age = int((datetime.now(timezone.utc) - self._loaded_at).total_seconds())
        else:
            age = 0
        return BudgetSnapshot(
            current_spend=self._spend,
            budget=Decimal(settings.llm_monthly_budget_usd),
            month=self._month or _current_month(),
            cache_age_seconds=age,
        )

    def _refresh_if_stale(self) -> None:
        now = datetime.now(timezone.utc)
        if self._loaded_at is None:
            self._refresh_from_db(now)
            return
        if now - self._loaded_at > _TTL:
            self._refresh_from_db(now)
            return
        if self._month != _current_month():
            self._refresh_from_db(now)

    def _refresh_from_db(self, now: datetime) -> None:
        month = _current_month()
        start = datetime(month.year, month.month, 1, tzinfo=timezone.utc)
        end_month = _start_of_next_month(month)
        end = datetime(end_month.year, end_month.month, 1, tzinfo=timezone.utc)
        try:
            with get_session() as session:
                total = session.execute(
                    select(func.coalesce(func.sum(LLMUsageModel.cost_estimate), 0))
                    .where(LLMUsageModel.timestamp >= start)
                    .where(LLMUsageModel.timestamp < end)
                ).scalar_one()
                self._spend = Decimal(total)
                self._month = month
                self._loaded_at = now
        except Exception as exc:  # noqa: BLE001 — observability falha gracefully
            logger.error("budget refresh failed: {}", exc)
            # Cold start fallback: gate permissivo até próximo refresh.
            if self._month is None:
                self._spend = Decimal("0")
                self._month = month
                self._loaded_at = now


_GATE: BudgetGate | None = None


def get_budget_gate() -> BudgetGate:
    global _GATE
    if _GATE is None:
        _GATE = BudgetGate()
    return _GATE


def _reset_for_tests() -> None:
    global _GATE
    _GATE = None


class BudgetGateCallbackHandler(BaseCallbackHandler):
    def __init__(self, gate: BudgetGate | None = None) -> None:
        self._gate = gate or get_budget_gate()

    def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        try:
            self._gate.check_or_raise()
        except BudgetExceededError as exc:
            role = (metadata or {}).get("function_role", "unknown")
            logger.warning(
                "LLM call blocked by budget gate: role={} spend={} budget={}",
                role,
                exc.current_spend,
                exc.budget,
            )
            raise

    def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        md = metadata or {}
        provider_raw = md.get("provider")
        if isinstance(provider_raw, LLMProvider):
            provider = provider_raw
        elif provider_raw:
            try:
                provider = LLMProvider(provider_raw)
            except ValueError:
                logger.warning("budget callback: unknown provider {}", provider_raw)
                return
        else:
            logger.warning("budget callback: missing provider/model metadata")
            return
        model = md.get("model")
        if not model:
            logger.warning("budget callback: missing provider/model metadata")
            return
        usage = (response.llm_output or {}).get("token_usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        cost = cost_estimate(provider, model, input_tokens, output_tokens)
        self._gate.record(cost)

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        # Failed call doesn't count — aligned with PRD §7.5.9.
        return None
