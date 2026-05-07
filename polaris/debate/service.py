from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from loguru import logger
from sqlalchemy.orm import Session

from polaris.cards.repository import (
    CreditCardPurchaseRepository,
    CreditCardRepository,
    InvoiceRepository,
)
from polaris.conversation.service import ConversationSessionService
from polaris.debate.agents._base import BaseAgent
from polaris.debate.domain.services.missing_info_aggregator import (
    MissingInfoAggregator,
    MissingInfoOutcome,
)
from polaris.debate.domain.services.round_1 import Round1Result, Round1Runner
from polaris.debate.domain.services.round_2 import Round2Result, Round2Runner
from polaris.debate.domain.services.round_3 import Round3Result, Round3Runner
from polaris.debate.domain.services.snapshot_builder import (
    SnapshotBuilder,
    _AffordabilityInput,
    _CashflowInput,
    _CommitmentsInput,
    _HistoryMeta,
    _MarketInput,
    _PatternsInput,
)
from polaris.debate.domain.snapshot import (
    CardCommitment,
    CategoryAverage,
    DecisionRequest,
    IncomeContext,
    MarketAssumption,
    MonthlyAffordability,
    MonthlyCashflow,
    Snapshot,
)
from polaris.debate.mapper import AgentMessageMapper
from polaris.debate.repository import DebateSessionRepository
from polaris.expenses.repository import (
    BankTransactionRepository,
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.forecasts._helpers import first_day_of_month, iter_months, last_day_of_month
from polaris.infra.db.enums import ConversationState, DebateStatus
from polaris.market.repository import MarketRateRepository
from polaris.profile.repository import UserIncomeHistoryRepository


def _sum_decimals(values) -> Decimal:
    return sum(values, Decimal("0"))


def _monthly_purchase_impact(decision_request: DecisionRequest) -> Decimal:
    if decision_request.installment_value is not None:
        return decision_request.installment_value
    if decision_request.installments > 1:
        return decision_request.total_value / Decimal(decision_request.installments)
    return decision_request.total_value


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
        self._invoices = InvoiceRepository(session)
        self._cards = CreditCardRepository(session)
        self._market = MarketRateRepository(session)
        self._income = UserIncomeHistoryRepository(session)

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
        active_templates = self._templates.list_active()
        income_history_months = list(iter_months(current_month_str, 6, direction="backward"))
        observed_income_by_month = self._bank.aggregate_inflows_by_month(
            sorted(set(future_months + income_history_months))
        )
        latest_income = self._income.latest(telegram_user_id)
        income_history_values = [
            observed_income_by_month.get(m, Decimal("0"))
            for m in income_history_months
            if observed_income_by_month.get(m, Decimal("0")) > Decimal("0")
        ]
        if latest_income is not None:
            expected_monthly_income = latest_income.monthly_income
            income_source = (
                f"declared:{latest_income.income_source}@{latest_income.effective_date.isoformat()}"
            )
            income_ctx = IncomeContext(
                monthly_income=latest_income.monthly_income,
                source=latest_income.income_source,
                effective_date=latest_income.effective_date,
                days_since=(today - latest_income.effective_date).days,
            )
        elif income_history_values:
            expected_monthly_income = _sum_decimals(income_history_values) / Decimal(
                len(income_history_values)
            )
            income_source = "observed_recent_inflows"
            income_ctx = IncomeContext(
                monthly_income=expected_monthly_income,
                source="observed_recent_inflows",
                effective_date=None,
                days_since=None,
            )
        else:
            expected_monthly_income = Decimal("0")
            income_source = "missing"
            income_ctx = IncomeContext(
                monthly_income=Decimal("0"),
                source="missing",
                effective_date=None,
                days_since=None,
            )
        monthly_purchase = _monthly_purchase_impact(decision_request)

        monthly_cashflows: list[MonthlyCashflow] = []
        monthly_affordability: list[MonthlyAffordability] = []
        projected_balance = current_balance
        for m in future_months:
            entries = self._entries.list_by_month(m)
            if entries:
                fixed_outflows = _sum_decimals(e.value for e in entries)
                fixed_outflows_paid = _sum_decimals(e.value for e in entries if e.paid)
                fixed_outflows_open = _sum_decimals(e.value for e in entries if not e.paid)
            elif active_templates:
                fixed_outflows = _sum_decimals(t.default_value for t in active_templates)
                fixed_outflows_paid = Decimal("0")
                fixed_outflows_open = fixed_outflows
            else:
                fixed_outflows = _sum_decimals(cashflow_agg.get(m, {}).values())
                fixed_outflows_paid = Decimal("0")
                fixed_outflows_open = fixed_outflows
            observed_inflows = observed_income_by_month.get(m, Decimal("0"))

            expected_income = max(observed_inflows, expected_monthly_income)
            remaining_income_for_balance = (
                max(expected_income - observed_inflows, Decimal("0"))
                if m == current_month_str
                else expected_income
            )
            card_outflows = _sum_decimals(
                invoice.total_value
                for invoice in self._invoices.list_drafts_due_between(
                    first_day_of_month(m), last_day_of_month(m)
                )
            )
            projected_balance_before_purchase = (
                projected_balance
                + remaining_income_for_balance
                - fixed_outflows_open
                - card_outflows
            )
            projected_balance_after_purchase = projected_balance_before_purchase - monthly_purchase
            free_cashflow_before_purchase = expected_income - fixed_outflows - card_outflows
            free_cashflow_after_purchase = free_cashflow_before_purchase - monthly_purchase
            projected_balance = projected_balance_before_purchase
            monthly_cashflows.append(
                MonthlyCashflow(
                    reference_month=m,
                    inflows=expected_income,
                    fixed_outflows=fixed_outflows,
                    card_outflows=card_outflows,
                    projected_balance_end=projected_balance,
                )
            )
            monthly_affordability.append(
                MonthlyAffordability(
                    reference_month=m,
                    observed_inflows=observed_inflows,
                    expected_income=expected_income,
                    fixed_outflows_total=fixed_outflows,
                    fixed_outflows_paid=fixed_outflows_paid,
                    fixed_outflows_open=fixed_outflows_open,
                    card_outflows=card_outflows,
                    new_purchase_installment=monthly_purchase,
                    free_cashflow_before_purchase=free_cashflow_before_purchase,
                    free_cashflow_after_purchase=free_cashflow_after_purchase,
                    projected_balance_before_purchase=projected_balance_before_purchase,
                    projected_balance_after_purchase=projected_balance_after_purchase,
                )
            )
        cashflow_input = _CashflowInput(
            current_balance=current_balance,
            months=tuple(monthly_cashflows),
        )
        first_affordable_month = next(
            (
                m.reference_month
                for m in monthly_affordability
                if m.free_cashflow_after_purchase >= Decimal("0")
            ),
            None,
        )
        affordability_input = _AffordabilityInput(
            months=tuple(monthly_affordability),
            first_affordable_month=first_affordable_month,
            income_source=income_source,
            income_months_considered=len(income_history_values),
        )

        # History meta — count distinct months with outflow data in the last 12
        last_12 = [_month_str(today, -i) for i in range(12)]
        history_agg = self._bank.aggregate_outflows_by_month_and_category(last_12)
        months_of_history = sum(
            1 for m in last_12 if history_agg.get(m) or self._entries.list_by_month(m)
        )

        last_3_months = [_month_str(today, -i) for i in range(3)]
        spend_3m = self._bank.aggregate_outflows_by_month_and_category(last_3_months)
        all_categories: set[str] = set()
        for m_data in spend_3m.values():
            all_categories.update(m_data.keys())
        category_averages = tuple(
            sorted(
                (
                    CategoryAverage(
                        category=cat,
                        avg_30d=spend_3m.get(last_3_months[0], {}).get(cat, Decimal("0")),
                        avg_90d=(
                            _sum_decimals(
                                spend_3m.get(m, {}).get(cat, Decimal("0")) for m in last_3_months
                            )
                            / Decimal("3")
                        ).quantize(Decimal("0.01")),
                    )
                    for cat in all_categories
                ),
                key=lambda c: c.category,
            )
        )
        personal_30d = spend_3m.get(last_3_months[0], {}).get("leisure_and_personal", Decimal("0"))
        personal_90d = (
            _sum_decimals(
                spend_3m.get(m, {}).get("leisure_and_personal", Decimal("0")) for m in last_3_months
            )
            / Decimal("3")
        ).quantize(Decimal("0.01"))
        subscriptions_total_monthly = spend_3m.get(last_3_months[0], {}).get(
            "subscriptions", Decimal("0")
        )
        patterns_input = _PatternsInput(
            categories=category_averages,
            personal_30d=personal_30d,
            personal_90d=personal_90d,
            subscriptions_total_monthly=subscriptions_total_monthly,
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
            has_spending_patterns_data=bool(category_averages),
        )

        return SnapshotBuilder.build(
            decision_request=decision_request,
            cashflow_input=cashflow_input,
            affordability_input=affordability_input,
            reserve_input=None,
            patterns_input=patterns_input,
            commitments_input=commitments_input,
            market_input=market_input,
            history_meta=history_meta,
            income=income_ctx,
        )


class DebateService:
    def __init__(self, session: Session) -> None:
        self._repo = DebateSessionRepository(session)

    def run_round_1(
        self,
        *,
        debate_id: str,
        agents: tuple[BaseAgent, ...],
        deadline_s: float = 45.0,
    ) -> Round1Result:
        debate = self._repo.load(debate_id)
        if debate is None:
            raise ValueError(f"debate {debate_id} not found")
        runner = Round1Runner(agents=agents)
        result = runner.run(snapshot=debate.snapshot, deadline_s=deadline_s)
        debate.r1_messages = [AgentMessageMapper.to_json(m) for m in result.messages]
        self._repo.save(debate)
        logger.info(
            "debate.round1_completed id={} messages={} failures={} stances={}",
            debate_id,
            len(result.messages),
            len(result.failures),
            [(m.agent.value, m.stance.value, m.confidence.value) for m in result.messages],
        )
        return result

    def run_round_2(
        self,
        *,
        debate_id: str,
        agents: tuple[BaseAgent, ...],
        deadline_s: float = 25.0,
    ) -> Round2Result:
        debate = self._repo.load(debate_id)
        if debate is None:
            raise ValueError(f"debate {debate_id} not found")
        if not debate.r1_messages:
            raise ValueError(f"debate {debate_id} has no R1 messages")
        r1 = tuple(AgentMessageMapper.from_json(d) for d in debate.r1_messages)
        runner = Round2Runner(agents=agents)
        result = runner.run(snapshot=debate.snapshot, r1_messages=r1, deadline_s=deadline_s)
        debate.r2_messages = [AgentMessageMapper.to_json(m) for m in result.messages]
        self._repo.save(debate)
        logger.info(
            "debate.round2_completed id={} messages={} failures={} should_run_r3={} stances={}",
            debate_id,
            len(result.messages),
            len(result.failures),
            result.should_run_r3,
            [(m.agent.value, m.stance.value, m.confidence.value) for m in result.messages],
        )
        return result

    def run_round_3(
        self,
        *,
        debate_id: str,
        agents: tuple[BaseAgent, ...],
        deadline_s: float = 25.0,
    ) -> Round3Result:
        debate = self._repo.load(debate_id)
        if debate is None:
            raise ValueError(f"debate {debate_id} not found")
        if not debate.r1_messages:
            raise ValueError(f"debate {debate_id} has no R1 messages")
        if not debate.r2_messages:
            raise ValueError(f"debate {debate_id} has no R2 messages")
        r1 = tuple(AgentMessageMapper.from_json(d) for d in debate.r1_messages)
        r2 = tuple(AgentMessageMapper.from_json(d) for d in debate.r2_messages)
        runner = Round3Runner(agents=agents)
        result = runner.run(
            snapshot=debate.snapshot,
            r1_messages=r1,
            r2_messages=r2,
            deadline_s=deadline_s,
        )
        debate.r3_messages = [AgentMessageMapper.to_json(m) for m in result.messages]
        self._repo.save(debate)
        logger.info(
            "debate.round3_completed id={} messages={} failures={} stances={}",
            debate_id,
            len(result.messages),
            len(result.failures),
            [(m.agent.value, m.stance.value, m.confidence.value) for m in result.messages],
        )
        return result

    def aggregate_after_round_1(
        self,
        *,
        debate_id: str,
        conversation_service: ConversationSessionService,
    ) -> MissingInfoOutcome:
        debate = self._repo.load(debate_id)
        if debate is None:
            raise ValueError(f"debate {debate_id} not found")
        if not debate.r1_messages:
            raise ValueError(f"debate {debate_id} has no R1 messages")
        r1 = tuple(AgentMessageMapper.from_json(d) for d in debate.r1_messages)
        outcome = MissingInfoAggregator().aggregate(r1)
        logger.info("debate.aggregate_after_r1 id={} outcome={}", debate_id, outcome.kind)

        if outcome.kind == "pause":
            question = outcome.pause_question
            assert question is not None
            self._repo.abandon_other_paused_for_user(
                telegram_user_id=debate.telegram_user_id,
                except_debate_id=debate.id,
            )
            debate.status = DebateStatus.paused_awaiting_user
            debate.pending_question = {
                "topic": question.topic,
                "requesting_agents": [a.value for a in question.requesting_agents],
                "original_phrasings": list(question.original_phrasings),
                "round": 1,
            }
            self._repo.save(debate)
            now = datetime.now(UTC)
            conversation_service.set_state(
                debate.telegram_user_id,
                state=ConversationState.awaiting_debate_answer,
                payload={"debate_id": debate.id},
                now=now,
            )
        return outcome

    def run_decision_graph(
        self,
        *,
        debate_id: str,
        agents: tuple[BaseAgent, ...],
        judge_fn,
        formatter_fn,
        session_factory=None,
        checkpointer=None,
        timeouts=None,
    ):
        from polaris.debate.graph.builder import build_debate_graph
        from polaris.infra.db.engine import get_session

        debate = self._repo.load(debate_id)
        if debate is None:
            raise ValueError(f"debate {debate_id} not found")

        factory = session_factory or get_session
        graph = build_debate_graph(
            agents=agents,
            session_factory=factory,
            judge_fn=judge_fn,
            formatter_fn=formatter_fn,
            checkpointer=checkpointer,
            timeouts=timeouts,
        )
        from polaris.debate.mapper import SnapshotMapper as _SM

        initial = {
            "debate_id": debate.id,
            "telegram_user_id": debate.telegram_user_id,
            "snapshot": _SM.to_json(debate.snapshot),
            "r1_messages": debate.r1_messages or [],
            "r2_messages": debate.r2_messages or [],
            "r3_messages": debate.r3_messages or [],
            "pending_question": debate.pending_question,
            "status": debate.status.value,
        }
        return graph.invoke(initial, config={"configurable": {"thread_id": debate.id}})

    def resume_with_user_answer(
        self,
        *,
        debate_id: str,
        answer: str,
        conversation_service: ConversationSessionService,
    ) -> None:
        debate = self._repo.load(debate_id)
        if debate is None:
            raise ValueError(f"debate {debate_id} not found")
        if debate.status != DebateStatus.paused_awaiting_user:
            raise ValueError(f"debate {debate_id} is not paused (status={debate.status.value})")
        if debate.pending_question is None:
            raise ValueError(f"debate {debate_id} has no pending question")
        phrasings = debate.pending_question.get("original_phrasings") or []
        question_text = "; ".join(phrasings) if phrasings else "<unknown>"
        debate.snapshot = debate.snapshot.with_user_context(question_text, answer)
        debate.status = DebateStatus.running
        debate.pending_question = None
        self._repo.save(debate)
        now = datetime.now(UTC)
        conversation_service.reset_to_idle(debate.telegram_user_id, now=now)
