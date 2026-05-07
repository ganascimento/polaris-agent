from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from polaris.db.models.debate_session import DebateSessionModel
from polaris.debate.domain.agent_message import (
    AgentMessage as DomainAgentMessage,
)
from polaris.debate.domain.agent_message import (
    AgentName,
    Confidence,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.domain.debate_session import DebateSession
from polaris.debate.domain.exceptions import (
    AgentMessageInvalidError,
    SnapshotDeserializationError,
)
from polaris.debate.domain.snapshot import (
    AffordabilityProjection,
    CardCommitment,
    CashflowProjection,
    CategoryAverage,
    CreditCardCommitments,
    DataQuality,
    DataQualityCaveat,
    DecisionRequest,
    EmergencyReserve,
    IncomeContext,
    MarketAssumption,
    MarketAssumptions,
    MonthlyAffordability,
    MonthlyCashflow,
    Snapshot,
    SpendingAnomaly,
    SpendingPatterns,
    UserSuppliedContext,
)
from polaris.debate.schemas.agent_message import AgentMessage as PydanticAgentMessage
from polaris.debate.schemas.agent_message import RespondsTo as PydanticRespondsTo

_SNAPSHOT_REQUIRED_KEYS = (
    "decision_request",
    "cashflow_projection",
    "emergency_reserve",
    "spending_patterns",
    "credit_card_commitments",
    "market_assumptions",
    "data_quality",
    "user_supplied_context",
)


def _require(d: dict[str, Any], key: str) -> Any:
    if key not in d:
        raise SnapshotDeserializationError(f"missing field: {key}")
    return d[key]


def _dr_to(dr: DecisionRequest) -> dict[str, Any]:
    return {
        "description": dr.description,
        "total_value": str(dr.total_value),
        "installments": dr.installments,
        "installment_value": (
            str(dr.installment_value) if dr.installment_value is not None else None
        ),
        "intended_date": dr.intended_date.isoformat() if dr.intended_date is not None else None,
        "user_intent": dr.user_intent,
    }


def _dr_from(d: dict[str, Any]) -> DecisionRequest:
    iv_raw = _require(d, "installment_value")
    id_raw = _require(d, "intended_date")
    return DecisionRequest(
        description=_require(d, "description"),
        total_value=Decimal(_require(d, "total_value")),
        installments=_require(d, "installments"),
        installment_value=Decimal(iv_raw) if iv_raw is not None else None,
        intended_date=date.fromisoformat(id_raw) if id_raw is not None else None,
        user_intent=_require(d, "user_intent"),
    )


def _mc_to(mc: MonthlyCashflow) -> dict[str, Any]:
    return {
        "reference_month": mc.reference_month,
        "inflows": str(mc.inflows),
        "fixed_outflows": str(mc.fixed_outflows),
        "card_outflows": str(mc.card_outflows),
        "projected_balance_end": str(mc.projected_balance_end),
    }


def _mc_from(d: dict[str, Any]) -> MonthlyCashflow:
    return MonthlyCashflow(
        reference_month=_require(d, "reference_month"),
        inflows=Decimal(_require(d, "inflows")),
        fixed_outflows=Decimal(_require(d, "fixed_outflows")),
        card_outflows=Decimal(_require(d, "card_outflows")),
        projected_balance_end=Decimal(_require(d, "projected_balance_end")),
    )


def _cp_to(cp: CashflowProjection) -> dict[str, Any]:
    return {
        "current_balance": str(cp.current_balance),
        "months": [_mc_to(m) for m in cp.months],
    }


def _cp_from(d: dict[str, Any]) -> CashflowProjection:
    return CashflowProjection(
        current_balance=Decimal(_require(d, "current_balance")),
        months=tuple(_mc_from(m) for m in _require(d, "months")),
    )


def _monthly_purchase_impact(dr: DecisionRequest) -> Decimal:
    if dr.installment_value is not None:
        return dr.installment_value
    if dr.installments > 1:
        return dr.total_value / Decimal(dr.installments)
    return dr.total_value


def _maff_to(ma: MonthlyAffordability) -> dict[str, Any]:
    return {
        "reference_month": ma.reference_month,
        "observed_inflows": str(ma.observed_inflows),
        "expected_income": str(ma.expected_income),
        "fixed_outflows_total": str(ma.fixed_outflows_total),
        "fixed_outflows_paid": str(ma.fixed_outflows_paid),
        "fixed_outflows_open": str(ma.fixed_outflows_open),
        "card_outflows": str(ma.card_outflows),
        "new_purchase_installment": str(ma.new_purchase_installment),
        "free_cashflow_before_purchase": str(ma.free_cashflow_before_purchase),
        "free_cashflow_after_purchase": str(ma.free_cashflow_after_purchase),
        "projected_balance_before_purchase": str(ma.projected_balance_before_purchase),
        "projected_balance_after_purchase": str(ma.projected_balance_after_purchase),
    }


def _maff_from(d: dict[str, Any]) -> MonthlyAffordability:
    return MonthlyAffordability(
        reference_month=_require(d, "reference_month"),
        observed_inflows=Decimal(_require(d, "observed_inflows")),
        expected_income=Decimal(_require(d, "expected_income")),
        fixed_outflows_total=Decimal(_require(d, "fixed_outflows_total")),
        fixed_outflows_paid=Decimal(_require(d, "fixed_outflows_paid")),
        fixed_outflows_open=Decimal(_require(d, "fixed_outflows_open")),
        card_outflows=Decimal(_require(d, "card_outflows")),
        new_purchase_installment=Decimal(_require(d, "new_purchase_installment")),
        free_cashflow_before_purchase=Decimal(_require(d, "free_cashflow_before_purchase")),
        free_cashflow_after_purchase=Decimal(_require(d, "free_cashflow_after_purchase")),
        projected_balance_before_purchase=Decimal(_require(d, "projected_balance_before_purchase")),
        projected_balance_after_purchase=Decimal(_require(d, "projected_balance_after_purchase")),
    )


def _ap_to(ap: AffordabilityProjection) -> dict[str, Any]:
    return {
        "months": [_maff_to(m) for m in ap.months],
        "first_affordable_month": ap.first_affordable_month,
        "income_source": ap.income_source,
        "income_months_considered": ap.income_months_considered,
    }


def _ap_from(d: dict[str, Any]) -> AffordabilityProjection:
    return AffordabilityProjection(
        months=tuple(_maff_from(m) for m in _require(d, "months")),
        first_affordable_month=_require(d, "first_affordable_month"),
        income_source=_require(d, "income_source"),
        income_months_considered=_require(d, "income_months_considered"),
    )


def _ap_from_legacy_cashflow(
    cp: CashflowProjection, dr: DecisionRequest
) -> AffordabilityProjection:
    monthly_impact = _monthly_purchase_impact(dr)
    months = tuple(
        MonthlyAffordability(
            reference_month=m.reference_month,
            observed_inflows=m.inflows,
            expected_income=m.inflows,
            fixed_outflows_total=m.fixed_outflows,
            fixed_outflows_paid=Decimal("0"),
            fixed_outflows_open=m.fixed_outflows,
            card_outflows=m.card_outflows,
            new_purchase_installment=monthly_impact,
            free_cashflow_before_purchase=m.inflows - m.fixed_outflows - m.card_outflows,
            free_cashflow_after_purchase=m.inflows
            - m.fixed_outflows
            - m.card_outflows
            - monthly_impact,
            projected_balance_before_purchase=m.projected_balance_end,
            projected_balance_after_purchase=m.projected_balance_end - monthly_impact,
        )
        for m in cp.months
    )
    first_affordable = next(
        (
            m.reference_month
            for m in months
            if m.free_cashflow_after_purchase >= Decimal("0")
        ),
        None,
    )
    return AffordabilityProjection(
        months=months,
        first_affordable_month=first_affordable,
        income_source="legacy_cashflow",
        income_months_considered=0,
    )


def _er_to(er: EmergencyReserve) -> dict[str, Any]:
    return {
        "current_value": str(er.current_value),
        "target_months": er.target_months,
        "coverage_months": str(er.coverage_months),
        "coverage_pct": str(er.coverage_pct),
    }


def _er_from(d: dict[str, Any]) -> EmergencyReserve:
    return EmergencyReserve(
        current_value=Decimal(_require(d, "current_value")),
        target_months=_require(d, "target_months"),
        coverage_months=Decimal(_require(d, "coverage_months")),
        coverage_pct=Decimal(_require(d, "coverage_pct")),
    )


def _ca_to(ca: CategoryAverage) -> dict[str, Any]:
    return {
        "category": ca.category,
        "avg_30d": str(ca.avg_30d),
        "avg_90d": str(ca.avg_90d),
    }


def _ca_from(d: dict[str, Any]) -> CategoryAverage:
    return CategoryAverage(
        category=_require(d, "category"),
        avg_30d=Decimal(_require(d, "avg_30d")),
        avg_90d=Decimal(_require(d, "avg_90d")),
    )


def _sa_to(sa: SpendingAnomaly) -> dict[str, Any]:
    return {
        "category": sa.category,
        "reference_month": sa.reference_month,
        "value": str(sa.value),
        "pct_above_avg": str(sa.pct_above_avg),
    }


def _sa_from(d: dict[str, Any]) -> SpendingAnomaly:
    return SpendingAnomaly(
        category=_require(d, "category"),
        reference_month=_require(d, "reference_month"),
        value=Decimal(_require(d, "value")),
        pct_above_avg=Decimal(_require(d, "pct_above_avg")),
    )


def _sp_to(sp: SpendingPatterns) -> dict[str, Any]:
    return {
        "categories": [_ca_to(c) for c in sp.categories],
        "personal_30d": str(sp.personal_30d),
        "personal_90d": str(sp.personal_90d),
        "subscriptions_total_monthly": str(sp.subscriptions_total_monthly),
        "recent_anomalies": [_sa_to(a) for a in sp.recent_anomalies],
    }


def _sp_from(d: dict[str, Any]) -> SpendingPatterns:
    return SpendingPatterns(
        categories=tuple(_ca_from(c) for c in _require(d, "categories")),
        personal_30d=Decimal(_require(d, "personal_30d")),
        personal_90d=Decimal(_require(d, "personal_90d")),
        subscriptions_total_monthly=Decimal(_require(d, "subscriptions_total_monthly")),
        recent_anomalies=tuple(_sa_from(a) for a in _require(d, "recent_anomalies")),
    )


def _cc_to(cc: CardCommitment) -> dict[str, Any]:
    return {
        "purchase_id": cc.purchase_id,
        "card_nickname": cc.card_nickname,
        "description": cc.description,
        "monthly_value": str(cc.monthly_value),
        "installments_remaining": cc.installments_remaining,
        "last_installment_month": cc.last_installment_month,
    }


def _cc_from(d: dict[str, Any]) -> CardCommitment:
    return CardCommitment(
        purchase_id=_require(d, "purchase_id"),
        card_nickname=_require(d, "card_nickname"),
        description=_require(d, "description"),
        monthly_value=Decimal(_require(d, "monthly_value")),
        installments_remaining=_require(d, "installments_remaining"),
        last_installment_month=_require(d, "last_installment_month"),
    )


def _ccc_to(ccc: CreditCardCommitments) -> dict[str, Any]:
    return {
        "active": [_cc_to(c) for c in ccc.active],
        "total_monthly": str(ccc.total_monthly),
        "freed_next_month": str(ccc.freed_next_month),
        "freed_in_3_months": str(ccc.freed_in_3_months),
    }


def _ccc_from(d: dict[str, Any]) -> CreditCardCommitments:
    return CreditCardCommitments(
        active=tuple(_cc_from(c) for c in _require(d, "active")),
        total_monthly=Decimal(_require(d, "total_monthly")),
        freed_next_month=Decimal(_require(d, "freed_next_month")),
        freed_in_3_months=Decimal(_require(d, "freed_in_3_months")),
    )


def _ma_to(ma: MarketAssumption) -> dict[str, Any]:
    return {
        "key": ma.key,
        "value": str(ma.value),
        "unit": ma.unit,
        "updated_at": ma.updated_at.isoformat(),
    }


def _ma_from(d: dict[str, Any]) -> MarketAssumption:
    return MarketAssumption(
        key=_require(d, "key"),
        value=Decimal(_require(d, "value")),
        unit=_require(d, "unit"),
        updated_at=datetime.fromisoformat(_require(d, "updated_at")),
    )


def _mas_to(mas: MarketAssumptions) -> dict[str, Any]:
    return {"rates": [_ma_to(r) for r in mas.rates]}


def _mas_from(d: dict[str, Any]) -> MarketAssumptions:
    return MarketAssumptions(rates=tuple(_ma_from(r) for r in _require(d, "rates")))


def _dqc_to(dqc: DataQualityCaveat) -> dict[str, Any]:
    return {"field": dqc.field, "reason": dqc.reason}


def _dqc_from(d: dict[str, Any]) -> DataQualityCaveat:
    return DataQualityCaveat(field=_require(d, "field"), reason=_require(d, "reason"))


def _dq_to(dq: DataQuality) -> dict[str, Any]:
    return {
        "caveats": [_dqc_to(c) for c in dq.caveats],
        "months_of_history": dq.months_of_history,
        "has_emergency_reserve_data": dq.has_emergency_reserve_data,
        "has_market_rates": dq.has_market_rates,
        "has_spending_patterns_data": dq.has_spending_patterns_data,
    }


def _dq_from(d: dict[str, Any]) -> DataQuality:
    # has_spending_patterns_data added later — default False for legacy payloads.
    return DataQuality(
        caveats=tuple(_dqc_from(c) for c in _require(d, "caveats")),
        months_of_history=_require(d, "months_of_history"),
        has_emergency_reserve_data=_require(d, "has_emergency_reserve_data"),
        has_market_rates=_require(d, "has_market_rates"),
        has_spending_patterns_data=d.get("has_spending_patterns_data", False),
    )


def _usc_to(usc: UserSuppliedContext) -> dict[str, Any]:
    return {"entries": [list(e) for e in usc.entries]}


def _usc_from(d: dict[str, Any]) -> UserSuppliedContext:
    raw = _require(d, "entries")
    return UserSuppliedContext(entries=tuple(tuple(e) for e in raw))  # type: ignore[arg-type]


def _income_to(income: IncomeContext) -> dict[str, Any]:
    return {
        "monthly_income": str(income.monthly_income),
        "source": income.source,
        "effective_date": (
            income.effective_date.isoformat() if income.effective_date is not None else None
        ),
        "days_since": income.days_since,
    }


def _income_from(d: dict[str, Any] | None) -> IncomeContext:
    if d is None:
        return IncomeContext(
            monthly_income=Decimal("0"),
            source="missing",
            effective_date=None,
            days_since=None,
        )
    eff = d.get("effective_date")
    return IncomeContext(
        monthly_income=Decimal(_require(d, "monthly_income")),
        source=_require(d, "source"),
        effective_date=date.fromisoformat(eff) if eff is not None else None,
        days_since=d.get("days_since"),
    )


def _spending_patterns_is_empty(sp: SpendingPatterns) -> bool:
    return (
        not sp.categories
        and not sp.recent_anomalies
        and sp.personal_30d == Decimal("0")
        and sp.personal_90d == Decimal("0")
        and sp.subscriptions_total_monthly == Decimal("0")
    )


class SnapshotMapper:
    @staticmethod
    def to_json(snapshot: Snapshot) -> dict[str, Any]:
        return {
            "decision_request": _dr_to(snapshot.decision_request),
            "cashflow_projection": _cp_to(snapshot.cashflow_projection),
            "affordability_projection": _ap_to(snapshot.affordability_projection),
            "emergency_reserve": _er_to(snapshot.emergency_reserve),
            "spending_patterns": _sp_to(snapshot.spending_patterns),
            "credit_card_commitments": _ccc_to(snapshot.credit_card_commitments),
            "market_assumptions": _mas_to(snapshot.market_assumptions),
            "data_quality": _dq_to(snapshot.data_quality),
            "user_supplied_context": _usc_to(snapshot.user_supplied_context),
            "income": _income_to(snapshot.income),
        }

    @staticmethod
    def from_json(payload: dict[str, Any]) -> Snapshot:
        for key in _SNAPSHOT_REQUIRED_KEYS:
            if key not in payload:
                raise SnapshotDeserializationError(f"missing field: {key}")
        decision_request = _dr_from(payload["decision_request"])
        cashflow_projection = _cp_from(payload["cashflow_projection"])
        affordability_projection = (
            _ap_from(payload["affordability_projection"])
            if "affordability_projection" in payload
            else _ap_from_legacy_cashflow(cashflow_projection, decision_request)
        )
        return Snapshot(
            decision_request=decision_request,
            cashflow_projection=cashflow_projection,
            affordability_projection=affordability_projection,
            emergency_reserve=_er_from(payload["emergency_reserve"]),
            spending_patterns=_sp_from(payload["spending_patterns"]),
            credit_card_commitments=_ccc_from(payload["credit_card_commitments"]),
            market_assumptions=_mas_from(payload["market_assumptions"]),
            data_quality=_dq_from(payload["data_quality"]),
            user_supplied_context=_usc_from(payload["user_supplied_context"]),
            income=_income_from(payload.get("income")),
        )

    @staticmethod
    def to_prompt_dict(snapshot: Snapshot, *, agent_name: str | None = None) -> dict[str, Any]:
        """Lean payload for LLM agents.

        Differences vs to_json (persistence):
        - cashflow_projection: only current_balance (drops 12-month array)
        - affordability_projection.months: trimmed to first 3
        - income: top-level block (was buried in affordability_projection.income_source)
        - spending_patterns: omitted when fully empty
        - market_assumptions: only sent to InvestmentsAgent (others don't use it)
        - user_supplied_context: omitted when no entries
        """
        ap = snapshot.affordability_projection
        payload: dict[str, Any] = {
            "decision_request": _dr_to(snapshot.decision_request),
            "income": _income_to(snapshot.income),
            "cashflow_projection": {
                "current_balance": str(snapshot.cashflow_projection.current_balance),
            },
            "affordability_projection": {
                "months": [_maff_to(m) for m in ap.months[:3]],
                "first_affordable_month": ap.first_affordable_month,
                "income_source": ap.income_source,
                "income_months_considered": ap.income_months_considered,
            },
            "emergency_reserve": _er_to(snapshot.emergency_reserve),
            "credit_card_commitments": _ccc_to(snapshot.credit_card_commitments),
            "data_quality": _dq_to(snapshot.data_quality),
        }
        if not _spending_patterns_is_empty(snapshot.spending_patterns):
            payload["spending_patterns"] = _sp_to(snapshot.spending_patterns)
        if agent_name == "investments" and snapshot.market_assumptions.rates:
            payload["market_assumptions"] = _mas_to(snapshot.market_assumptions)
        if snapshot.user_supplied_context.entries:
            payload["user_supplied_context"] = _usc_to(snapshot.user_supplied_context)
        return payload


class AgentMessageMapper:
    @staticmethod
    def to_domain(p: PydanticAgentMessage) -> DomainAgentMessage:
        return DomainAgentMessage(
            agent=AgentName(p.agent),
            round=p.round,
            stance=Stance(p.stance),
            confidence=Confidence(p.confidence),
            key_arguments=tuple(p.key_arguments),
            data_used=tuple(p.data_used),
            responds_to=tuple(
                RespondsToRef(
                    agent=AgentName(r.agent),
                    argument_idx=r.argument_idx,
                    type=ResponseType(r.type),
                )
                for r in p.responds_to
            ),
            conditions=tuple(p.conditions),
            missing_info=tuple(p.missing_info),
        )

    @staticmethod
    def to_pydantic(d: DomainAgentMessage) -> PydanticAgentMessage:
        return PydanticAgentMessage(
            agent=d.agent.value,
            round=d.round,
            stance=d.stance.value,
            confidence=d.confidence.value,
            key_arguments=list(d.key_arguments),
            data_used=list(d.data_used),
            responds_to=[
                PydanticRespondsTo(
                    agent=r.agent.value,
                    argument_idx=r.argument_idx,
                    type=r.type.value,
                )
                for r in d.responds_to
            ],
            conditions=list(d.conditions),
            missing_info=list(d.missing_info),
        )

    @classmethod
    def to_json(cls, d: DomainAgentMessage) -> dict[str, Any]:
        return cls.to_pydantic(d).model_dump()

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> DomainAgentMessage:
        try:
            pyd = PydanticAgentMessage.model_validate(payload)
        except ValidationError as exc:
            raise AgentMessageInvalidError(errors=exc.errors()) from exc
        return cls.to_domain(pyd)


class DebateSessionMapper:
    """Standalone mapper — not subclassing Mapper[...] because the model column
    `snapshot_data` does not match the entity field `snapshot`, making the generic
    base's name-alignment validator fail structurally."""

    @staticmethod
    def to_entity(model: DebateSessionModel) -> DebateSession:
        return DebateSession(
            id=model.id,
            telegram_user_id=model.telegram_user_id,
            snapshot=SnapshotMapper.from_json(model.snapshot_data),
            status=model.status,
            r1_messages=model.r1_messages,
            r2_messages=model.r2_messages,
            r3_messages=model.r3_messages,
            verdict_data=model.verdict_data,
            pending_question=model.pending_question,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    @staticmethod
    def to_model(
        entity: DebateSession,
        *,
        row: DebateSessionModel | None = None,
    ) -> DebateSessionModel:
        target = row if row is not None else DebateSessionModel()
        if entity.id:
            target.id = entity.id
        target.telegram_user_id = entity.telegram_user_id
        target.snapshot_data = SnapshotMapper.to_json(entity.snapshot)
        target.status = entity.status
        target.r1_messages = entity.r1_messages
        target.r2_messages = entity.r2_messages
        target.r3_messages = entity.r3_messages
        target.verdict_data = entity.verdict_data
        target.pending_question = entity.pending_question
        if entity.created_at is not None:
            target.created_at = entity.created_at
        if entity.updated_at is not None:
            target.updated_at = entity.updated_at
        return target
