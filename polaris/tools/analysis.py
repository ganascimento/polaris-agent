from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import BaseModel, ValidationError

from polaris.debate.agents.conservative import ConservativeAgent
from polaris.debate.agents.investments import InvestmentsAgent
from polaris.debate.agents.quality_of_life import QualityOfLifeAgent
from polaris.debate.domain.exceptions import TimeBudgetExceededError
from polaris.debate.domain.services.judge import DeterministicJudge
from polaris.debate.domain.snapshot import DecisionRequest
from polaris.debate.formatter import DebateFormatter
from polaris.debate.orchestrator import DebateOrchestrator
from polaris.debate.repository import DebateSessionRepository
from polaris.debate.service import SnapshotService
from polaris.infra.db import engine as _engine_module
from polaris.infra.llm.budget import BudgetExceededError
from polaris.infra.llm.factory import get_llm
from polaris.profile.repository import UserIncomeHistoryRepository
from polaris.tools._schemas.analysis import (
    DeleteIncomeRecordInput,
    EvaluatePurchaseInput,
    GetFinancialProfileInput,
    GetRecentDecisionsInput,
    ListIncomeHistoryInput,
    SetMonthlyIncomeInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = (
    "analysis: evaluate purchase decisions via debate; record/list/delete monthly "
    "income (salário/renda/ganho/faturamento) — route ALL salary/income "
    "registration here, never to expenses; list prior decisions; "
    "'quanto sobra no fim do mês' style questions."
)


def _build_orchestrator(*, locale: str, session_factory) -> DebateOrchestrator:
    agents = (
        ConservativeAgent(llm_factory=get_llm),
        QualityOfLifeAgent(llm_factory=get_llm),
        InvestmentsAgent(llm_factory=get_llm),
    )
    judge = DeterministicJudge()
    formatter = DebateFormatter(llm_factory=get_llm, locale=locale)

    def _judge_fn(state: dict) -> dict[str, Any]:
        from polaris.debate.formatter._helpers import verdict_to_prompt_dict
        from polaris.debate.mapper import AgentMessageMapper, SnapshotMapper

        snapshot = SnapshotMapper.from_json(state["snapshot"])
        r1 = tuple(AgentMessageMapper.from_json(d) for d in (state.get("r1_messages") or []))
        r2 = tuple(AgentMessageMapper.from_json(d) for d in (state.get("r2_messages") or []))
        r3 = tuple(AgentMessageMapper.from_json(d) for d in (state.get("r3_messages") or []))
        verdict = judge.synthesize(
            snapshot=snapshot, r1_messages=r1, r2_messages=r2, r3_messages=r3
        )
        return verdict_to_prompt_dict(verdict, locale)

    def _formatter_fn(state: dict, *, deadline_s: float = 10.0) -> str:
        from decimal import Decimal as _Decimal

        from polaris.debate.domain.agent_message import AgentName, Confidence
        from polaris.debate.domain.services.judge import (
            Caveat,
            Recommendation,
            Verdict,
            WeightApplied,
        )

        v = state["verdict"]
        weights = tuple(
            WeightApplied(
                agent=AgentName(w["agent"]),
                weight=_Decimal(w["weight"]),
                reason=w["reason"],
            )
            for w in v.get("weights_applied", [])
        )
        caveats = tuple(Caveat(kind=c["kind"], detail=c["detail"]) for c in v.get("caveats", []))
        args_by_agent = {
            AgentName(a): tuple(args) for a, args in (v.get("arguments_by_agent") or {}).items()
        }
        verdict = Verdict(
            recommendation=Recommendation(v["recommendation"]),
            confidence=Confidence(v["confidence"]),
            rationale=v.get("rationale", ""),
            arguments_by_agent=args_by_agent,
            data_cited=tuple(v.get("data_cited", [])),
            weights_applied=weights,
            caveats=caveats,
        )
        return formatter.format(verdict, deadline_s=deadline_s)

    return DebateOrchestrator(
        session_factory=session_factory,
        agents=agents,
        judge_fn=_judge_fn,
        formatter_fn=_formatter_fn,
    )


def _build_evaluate_purchase(context: ToolContext):
    def _handler(args: EvaluatePurchaseInput) -> Result:
        decision_request = DecisionRequest(
            description=args.description,
            total_value=args.total_value,
            installments=args.installments,
            installment_value=args.installment_value,
            intended_date=args.intended_date,
            user_intent=args.user_intent,
        )
        with _engine_module.get_session() as session:
            try:
                if args.monthly_income is not None:
                    UserIncomeHistoryRepository(session).add(
                        telegram_user_id=context.telegram_user_id,
                        monthly_income=args.monthly_income,
                        effective_date=context.now.date(),
                        income_source="purchase_prompt",
                        now=context.now,
                    )
                snapshot = SnapshotService(session).materialize(
                    telegram_user_id=context.telegram_user_id,
                    decision_request=decision_request,
                    today=context.now.date(),
                )
                debate = DebateSessionRepository(session).create_with_snapshot(
                    telegram_user_id=context.telegram_user_id, snapshot=snapshot
                )
                debate_id = debate.id
                first_month = snapshot.cashflow_projection.months[0]
                first_affordability = snapshot.affordability_projection.months[0]
                session.commit()
            except Exception:
                session.rollback()
                raise
        # Log only after commit so a rollback doesn't leave a misleading
        # "debate_created" entry pointing to a debate that doesn't exist.
        logger.info(
            "analysis.evaluate_purchase: debate_created id={} uid={} description={!r} "
            "total={} installments={} installment_value={} current_balance={} "
            "first_month={} fixed_outflows={} projected_balance_end={} "
            "expected_income={} free_cashflow_after_purchase={} "
            "first_affordable_month={}",
            debate_id,
            context.telegram_user_id,
            decision_request.description,
            decision_request.total_value,
            decision_request.installments,
            decision_request.installment_value,
            snapshot.cashflow_projection.current_balance,
            first_month.reference_month,
            first_month.fixed_outflows,
            first_month.projected_balance_end,
            first_affordability.expected_income,
            first_affordability.free_cashflow_after_purchase,
            snapshot.affordability_projection.first_affordable_month,
        )

        try:
            orch = _build_orchestrator(
                locale=context.locale, session_factory=_engine_module.get_session
            )
            final = orch.run_decision_with_timeout(debate_id=debate_id)
        except TimeBudgetExceededError as exc:
            return Result.from_fail(
                ResultCode.external_dependency,
                f"debate exceeded global deadline ({exc.deadline_s:.0f}s)",
                retry_hint="try a simpler decision or wait",
            )
        except BudgetExceededError as exc:
            return Result.from_fail(
                ResultCode.external_dependency,
                f"monthly LLM budget exceeded: {exc}",
                retry_hint="wait for next month or increase LLM_MONTHLY_BUDGET_USD",
            )

        if final.get("status") == "paused_awaiting_user":
            return Result.from_ok(
                {
                    "status": "paused_awaiting_user",
                    "debate_id": debate_id,
                    "pending_question": final.get("pending_question"),
                    "formatted_response": None,
                }
            )

        verdict = final.get("verdict") or {}
        logger.info(
            "analysis.evaluate_purchase: debate_completed id={} status={} recommendation={} "
            "confidence={}",
            debate_id,
            final.get("status"),
            verdict.get("recommendation"),
            verdict.get("confidence"),
        )
        return Result.from_ok(
            {
                "status": "completed",
                "debate_id": debate_id,
                "recommendation": verdict.get("recommendation"),
                "confidence": verdict.get("confidence"),
                "formatted_response": final.get("formatted_response"),
            }
        )

    return _handler


def _record_to_dict(record) -> dict:
    return {
        "monthly_income": str(record.monthly_income),
        "income_source": record.income_source,
        "effective_date": record.effective_date.isoformat(),
        "recorded_at": record.created_at.isoformat(),
    }


def _build_set_monthly_income(context: ToolContext):
    def _handler(args: SetMonthlyIncomeInput) -> Result:
        effective_date = args.effective_date or context.now.date()
        with _engine_module.get_session() as session:
            try:
                record = UserIncomeHistoryRepository(session).add(
                    telegram_user_id=context.telegram_user_id,
                    monthly_income=args.monthly_income,
                    effective_date=effective_date,
                    income_source=args.income_source,
                    now=context.now,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return Result.from_ok({"record": _record_to_dict(record)})

    return _handler


def _build_get_financial_profile(context: ToolContext):
    def _handler(args: GetFinancialProfileInput) -> Result:
        _ = args
        with _engine_module.get_session() as session:
            try:
                record = UserIncomeHistoryRepository(session).latest(context.telegram_user_id)
                session.commit()
            except Exception:
                session.rollback()
                raise
        if record is None:
            return Result.from_ok({"profile": None})
        return Result.from_ok({"profile": _record_to_dict(record)})

    return _handler


def _build_list_income_history(context: ToolContext):
    def _handler(args: ListIncomeHistoryInput) -> Result:
        with _engine_module.get_session() as session:
            try:
                records = UserIncomeHistoryRepository(session).list(
                    context.telegram_user_id, limit=args.limit
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return Result.from_ok({"records": [_record_to_dict(r) for r in records]})

    return _handler


def _build_delete_income_record(context: ToolContext):
    def _handler(args: DeleteIncomeRecordInput) -> Result:
        with _engine_module.get_session() as session:
            try:
                deleted = UserIncomeHistoryRepository(session).delete(
                    telegram_user_id=context.telegram_user_id,
                    effective_date=args.effective_date,
                    monthly_income=args.monthly_income,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        if deleted == 0:
            return Result.from_fail(
                ResultCode.not_found,
                "no income record matched the given effective_date"
                + (" and monthly_income" if args.monthly_income is not None else ""),
                retry_hint="call list_income_history to see available records",
            )
        return Result.from_ok(
            {
                "deleted": deleted,
                "effective_date": args.effective_date.isoformat(),
                "monthly_income": (
                    str(args.monthly_income) if args.monthly_income is not None else None
                ),
            }
        )

    return _handler


def _build_get_recent_decisions(context: ToolContext):
    def _handler(args: GetRecentDecisionsInput) -> Result:
        with _engine_module.get_session() as session:
            try:
                debates = DebateSessionRepository(session).list_recent_for_user(
                    telegram_user_id=context.telegram_user_id, limit=args.limit
                )
                session.commit()
            except Exception:
                session.rollback()
                raise

        decisions: list[dict] = []
        for d in debates:
            verdict = d.verdict_data or {}
            recommendation = verdict.get("recommendation") if verdict else None
            confidence = verdict.get("confidence") if verdict else None
            caveats_count = len(verdict.get("caveats", [])) if verdict else 0
            if args.recommendation is not None and recommendation != args.recommendation:
                continue
            decisions.append(
                {
                    "id": d.id,
                    "status": d.status.value,
                    "description": d.snapshot.decision_request.description,
                    "total_value": str(d.snapshot.decision_request.total_value),
                    "recommendation": recommendation,
                    "confidence": confidence,
                    "caveats_count": caveats_count,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                    "updated_at": d.updated_at.isoformat() if d.updated_at else None,
                }
            )
        return Result.from_ok({"decisions": decisions})

    return _handler


def _wrap(handler_builder: Callable, model: type[BaseModel], name: str):
    def _build(context: ToolContext):
        inner = handler_builder(context)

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
            return inner(args)

        _wrapped.__name__ = name
        return _wrapped

    return _build


_wrap_evaluate_purchase = _wrap(
    _build_evaluate_purchase, EvaluatePurchaseInput, "evaluate_purchase"
)
_wrap_get_recent_decisions = _wrap(
    _build_get_recent_decisions, GetRecentDecisionsInput, "get_recent_decisions"
)
_wrap_set_monthly_income = _wrap(
    _build_set_monthly_income, SetMonthlyIncomeInput, "set_monthly_income"
)
_wrap_get_financial_profile = _wrap(
    _build_get_financial_profile, GetFinancialProfileInput, "get_financial_profile"
)
_wrap_list_income_history = _wrap(
    _build_list_income_history, ListIncomeHistoryInput, "list_income_history"
)
_wrap_delete_income_record = _wrap(
    _build_delete_income_record, DeleteIncomeRecordInput, "delete_income_record"
)


_TOOL_DEFS: list[tuple[str, str, Callable, type[BaseModel]]] = [
    (
        "evaluate_purchase",
        (
            "Evaluate a purchase via multi-agent debate. Inputs: description, total_value "
            "BRL, installments, installment_value, intended_date, user_intent, optional "
            "monthly_income. Returns recommendation/confidence/localized response; may pause "
            "for more info."
        ),
        _wrap_evaluate_purchase,
        EvaluatePurchaseInput,
    ),
    (
        "set_monthly_income",
        (
            "Append a monthly-income record to the user's history. Use when the user "
            "states their salary/renda/ganho/faturamento mensal — both 'meu salário é X' "
            "and 'recebi X esse mês'. effective_date defaults to today; pass it explicitly "
            "only if the user states a different month/date. Each call inserts a NEW row; "
            "the most recent (by effective_date, then recorded_at) is treated as the "
            "current monthly income."
        ),
        _wrap_set_monthly_income,
        SetMonthlyIncomeInput,
    ),
    (
        "get_financial_profile",
        (
            "Return the user's most recent monthly-income record (monthly_income, "
            "effective_date, income_source, recorded_at) used by purchase analysis. "
            "Returns {profile: null} if the user never declared income."
        ),
        _wrap_get_financial_profile,
        GetFinancialProfileInput,
    ),
    (
        "list_income_history",
        (
            "List the user's monthly-income history ordered by effective_date desc "
            "(then recorded_at desc). Filter: limit (default 10, max 50)."
        ),
        _wrap_list_income_history,
        ListIncomeHistoryInput,
    ),
    (
        "delete_income_record",
        (
            "Delete monthly-income record(s) by effective_date (REQUIRED). Optional "
            "monthly_income narrows to a specific row. Without monthly_income, deletes "
            "every record on that date. If the user gives only an amount, ASK for the "
            "date before calling — do not guess. Returns {deleted: int}."
        ),
        _wrap_delete_income_record,
        DeleteIncomeRecordInput,
    ),
    (
        "get_recent_decisions",
        (
            "List recent evaluated debates. Filters: limit (default 10, max 50), "
            "recommendation. Returns id/status/description/value/recommendation/confidence."
        ),
        _wrap_get_recent_decisions,
        GetRecentDecisionsInput,
    ),
]


def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
    if context is None:
        return []
    return [
        StructuredTool.from_function(
            name=name,
            description=desc,
            func=builder(context),
            args_schema=schema,
        )
        for name, desc, builder, schema in _TOOL_DEFS
    ]


register_group(
    ToolGroup(
        name="analysis",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
