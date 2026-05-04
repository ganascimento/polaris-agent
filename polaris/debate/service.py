from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from polaris.cards.repository import CreditCardPurchaseRepository, CreditCardRepository
from polaris.debate.domain.services.snapshot_builder import (
    SnapshotBuilder,
    _CashflowInput,
    _CommitmentsInput,
    _HistoryMeta,
    _MarketInput,
    _PatternsInput,
)
from polaris.debate.domain.snapshot import (
    CardCommitment,
    DecisionRequest,
    MarketAssumption,
    MonthlyCashflow,
    Snapshot,
)
from polaris.expenses.repository import (
    BankTransactionRepository,
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.forecasts._helpers import iter_months
from polaris.market.repository import MarketRateRepository


def _add_months(yyyy_mm: str, n: int) -> str:
    y, m = (int(x) for x in yyyy_mm.split("-"))
    m += n
    while m > 12:
        m -= 12
        y += 1
    return f"{y:04d}-{m:02d}"


def _month_str(ref: date, offset: int) -> str:
    y, m = ref.year, ref.month
    m += offset
    while m > 12:
        m -= 12
        y += 1
    while m < 1:
        m += 12
        y -= 1
    return f"{y:04d}-{m:02d}"


class SnapshotService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._bank = BankTransactionRepository(session)
        self._entries = FixedExpenseEntryRepository(session)
        self._templates = FixedExpenseTemplateRepository(session)
        self._purchases = CreditCardPurchaseRepository(session)
        self._cards = CreditCardRepository(session)
        self._market = MarketRateRepository(session)

    def materialize(
        self,
        *,
        telegram_user_id: int,
        decision_request: DecisionRequest,
        today: date,
    ) -> Snapshot:
        current_balance = self._bank.total_balance_until(today)

        # Cashflow projection — 12 months from current month
        current_month_str = today.strftime("%Y-%m")
        future_months = list(iter_months(current_month_str, 12, direction="forward"))
        cashflow_agg = self._bank.aggregate_outflows_by_month_and_category(future_months)

        monthly_cashflows = tuple(
            MonthlyCashflow(
                reference_month=m,
                inflows=Decimal("0"),
                fixed_outflows=sum(cashflow_agg.get(m, {}).values(), Decimal("0")),
                card_outflows=Decimal("0"),
                projected_balance_end=current_balance,
            )
            for m in future_months
        )
        cashflow_input = _CashflowInput(
            current_balance=current_balance,
            months=monthly_cashflows,
        )

        # History meta — count distinct months with outflow data in the last 12
        last_12 = [_month_str(today, -i) for i in range(12)]
        history_agg = self._bank.aggregate_outflows_by_month_and_category(last_12)
        months_of_history = sum(1 for m in last_12 if history_agg.get(m))

        # Spending patterns — minimal MVP stub
        patterns_input = _PatternsInput(
            categories=(),
            personal_30d=Decimal("0"),
            personal_90d=Decimal("0"),
            subscriptions_total_monthly=Decimal("0"),
            recent_anomalies=(),
        )

        # Credit card commitments
        active_purchases = self._purchases.list_active(
            card_id=None, current_month=current_month_str
        )

        card_commitments = []
        for p in active_purchases:
            card = self._cards.find_by_id(p.card_id)
            card_nickname = card.nickname if card is not None else ""
            remaining = p.installments_remaining(current_month=current_month_str)
            card_commitments.append(
                CardCommitment(
                    purchase_id=p.id or "",
                    card_nickname=card_nickname,
                    description=p.description,
                    monthly_value=p.monthly_value,
                    installments_remaining=remaining,
                    last_installment_month=p.last_installment_month,
                )
            )

        total_monthly = sum((p.monthly_value for p in active_purchases), Decimal("0"))
        freed_next_month = sum(
            (
                p.monthly_value
                for p in active_purchases
                if p.last_installment_month == current_month_str
            ),
            Decimal("0"),
        )
        cutoff_3m = _add_months(current_month_str, 3)
        freed_in_3_months = sum(
            (p.monthly_value for p in active_purchases if p.last_installment_month <= cutoff_3m),
            Decimal("0"),
        )

        commitments_input = _CommitmentsInput(
            active=tuple(card_commitments),
            total_monthly=total_monthly,
            freed_next_month=freed_next_month,
            freed_in_3_months=freed_in_3_months,
        )

        # Market rates
        rates_entities = self._market.list_all()
        market_rates = tuple(
            MarketAssumption(
                key=r.key,
                value=r.value,
                unit=r.unit,
                updated_at=r.updated_at,
            )
            for r in rates_entities
        )
        market_input = _MarketInput(rates=market_rates)

        history_meta = _HistoryMeta(
            months_of_history=months_of_history,
            has_emergency_reserve_data=False,
            has_market_rates=bool(rates_entities),
        )

        return SnapshotBuilder.build(
            decision_request=decision_request,
            cashflow_input=cashflow_input,
            reserve_input=None,
            patterns_input=patterns_input,
            commitments_input=commitments_input,
            market_input=market_input,
            history_meta=history_meta,
        )
