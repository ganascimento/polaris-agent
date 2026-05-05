from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import BaseModel, ValidationError

from polaris.db import engine as _engine_module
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
from polaris.llm.budget import BudgetExceededError
from polaris.llm.factory import get_llm
from polaris.tools._schemas.analysis import (
    EvaluatePurchaseInput,
    GetRecentDecisionsInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = (
    "evaluate financial decisions via multi-agent debate; list past evaluated decisions"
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
                snapshot = SnapshotService(session).materialize(
                    telegram_user_id=context.telegram_user_id,
                    decision_request=decision_request,
                    today=context.now.date(),
                )
                debate = DebateSessionRepository(session).create_with_snapshot(
                    telegram_user_id=context.telegram_user_id, snapshot=snapshot
                )
                debate_id = debate.id
                session.commit()
            except Exception:
                session.rollback()
                raise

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


_TOOL_DEFS: list[tuple[str, str, Callable, type[BaseModel]]] = [
    (
        "evaluate_purchase",
        (
            "Evaluate a purchase decision via multi-agent debate. "
            "Input: description, total_value (BRL, > 0), installments (default 1), "
            "installment_value, intended_date, user_intent. Returns recommendation, "
            "confidence, and a localized prose response. May pause and ask the user "
            "if agents need more information."
        ),
        _wrap_evaluate_purchase,
        EvaluatePurchaseInput,
    ),
    (
        "get_recent_decisions",
        (
            "List the most recent debates evaluated for the user. "
            "Filters: limit (default 10, max 50), recommendation (proceed | reject | "
            "proceed_with_conditions | no_recommendation). Returns id, status, description, "
            "total_value, recommendation, confidence, caveats_count, timestamps."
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
