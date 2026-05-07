from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from polaris.debate.domain.agent_message import (
    AgentMessage,
    AgentName,
    Confidence,
    ResponseType,
    Stance,
)
from polaris.debate.domain.services.missing_info_aggregator import AggregatedQuestion
from polaris.debate.domain.snapshot import Snapshot

# Only fields that come from real data sources gate confidence. While
# `emergency_reserve` and `spending_patterns` are stubs (no per-user feature
# yet), surfacing their absence as a critical caveat would force every verdict
# to confidence<=medium and rebaixaria todo agente high→medium for nothing.
# When the stubs ship a real implementation, add the field back here and gate
# on `has_emergency_reserve_data` / `has_spending_patterns_data` accordingly.
_CRITICAL_CAVEAT_FIELDS = frozenset({"cashflow_projection"})


class Recommendation(StrEnum):
    proceed = "proceed"
    reject = "reject"
    proceed_with_conditions = "proceed_with_conditions"
    no_recommendation = "no_recommendation"


@dataclass(frozen=True)
class WeightApplied:
    agent: AgentName
    weight: Decimal
    reason: str


@dataclass(frozen=True)
class Caveat:
    kind: Literal[
        "data_quality",
        "agent_failure",
        "cashflow_guard",
        "solo_missing_info",
        "unresolved_conditional",
        "pending_refute_after_r2",
    ]
    detail: str


@dataclass(frozen=True)
class Verdict:
    recommendation: Recommendation
    confidence: Confidence
    rationale: str
    arguments_by_agent: dict[AgentName, tuple[str, ...]]
    data_cited: tuple[str, ...]
    weights_applied: tuple[WeightApplied, ...]
    caveats: tuple[Caveat, ...]


@dataclass(frozen=True)
class JudgeThresholds:
    # Currency thresholds are BRL: Polaris is single-user pt-BR. If the project
    # ever ships multi-locale, these become per-user config.
    low_balance_pct_of_avg_fixed: Decimal = Decimal("0.20")
    low_balance_absolute: Decimal = Decimal("500")
    reserve_consolidated_months: int = 3
    low_personal_threshold_30d: Decimal = Decimal("100")
    marginal_impact_pct_of_avg_fixed: Decimal = Decimal("0.05")
    confidence_high_threshold_total_weight: Decimal = Decimal("0.6")
    confidence_low_threshold_message_count: int = 1


@dataclass(frozen=True)
class _Signals:
    low_balance: bool = False
    reserve_consolidated: bool = False
    low_personal: bool = False
    marginal_impact: bool = False
    current_cashflow_deficit_after_purchase: bool = False
    affordable_later: bool = False


def _avg_fixed_outflows_3m(snapshot: Snapshot) -> Decimal:
    months = snapshot.cashflow_projection.months[:3]
    if not months:
        return Decimal("0")
    total = sum((m.fixed_outflows for m in months), Decimal("0"))
    return total / Decimal(len(months))


def _signal_low_balance(snapshot: Snapshot, t: JudgeThresholds) -> bool:
    months = snapshot.cashflow_projection.months[:3]
    if not months:
        return False
    avg_fixed = _avg_fixed_outflows_3m(snapshot)
    threshold = max(avg_fixed * t.low_balance_pct_of_avg_fixed, t.low_balance_absolute)
    min_balance = min(m.projected_balance_end for m in months)
    return min_balance < threshold


def _signal_reserve_consolidated(snapshot: Snapshot, t: JudgeThresholds) -> bool:
    return snapshot.emergency_reserve.coverage_months >= Decimal(t.reserve_consolidated_months)


def _signal_low_personal(snapshot: Snapshot, t: JudgeThresholds) -> bool:
    # Without real spending-patterns data the stub returns 0 for everything,
    # which would otherwise dispatch the low_personal boost to quality_of_life
    # in every debate. Gate on the flag so the boost only fires once the data
    # source is wired up.
    if not snapshot.data_quality.has_spending_patterns_data:
        return False
    return snapshot.spending_patterns.personal_30d < t.low_personal_threshold_30d


def _signal_marginal_impact(snapshot: Snapshot, t: JudgeThresholds) -> bool:
    avg = _avg_fixed_outflows_3m(snapshot)
    if avg == 0:
        return False
    return snapshot.decision_request.total_value < avg * t.marginal_impact_pct_of_avg_fixed


def _monthly_purchase_impact(snapshot: Snapshot) -> Decimal:
    request = snapshot.decision_request
    if request.installment_value is not None:
        return request.installment_value
    if request.installments > 1:
        return request.total_value / Decimal(request.installments)
    return request.total_value


def _signal_cashflow_deficit_after_purchase(snapshot: Snapshot) -> bool:
    """Trip if any of the next 3 months go negative on cashflow OR balance after
    the purchase. Only inspecting month[0] would let an installment that breaks
    month 2 or 3 sneak through (e.g. purchase fits today but a fixed expense in
    the next month clears the balance)."""
    affordability_months = snapshot.affordability_projection.months[:3]
    if affordability_months:
        return any(
            m.free_cashflow_after_purchase < Decimal("0")
            or m.projected_balance_after_purchase < Decimal("0")
            for m in affordability_months
        )

    cashflow_months = snapshot.cashflow_projection.months[:3]
    if not cashflow_months:
        return False
    monthly_impact = _monthly_purchase_impact(snapshot)
    return any(
        m.projected_balance_end - monthly_impact < Decimal("0") for m in cashflow_months
    )


def _signal_affordable_later(snapshot: Snapshot) -> bool:
    projection = snapshot.affordability_projection
    if not projection.months or projection.first_affordable_month is None:
        return False
    return projection.first_affordable_month != projection.months[0].reference_month


def _compute_signals(snapshot: Snapshot, t: JudgeThresholds) -> _Signals:
    return _Signals(
        low_balance=_signal_low_balance(snapshot, t),
        reserve_consolidated=_signal_reserve_consolidated(snapshot, t),
        low_personal=_signal_low_personal(snapshot, t),
        marginal_impact=_signal_marginal_impact(snapshot, t),
        current_cashflow_deficit_after_purchase=_signal_cashflow_deficit_after_purchase(snapshot),
        affordable_later=_signal_affordable_later(snapshot),
    )


def _resolve_conditional(condition: str, snapshot: Snapshot, signals: _Signals) -> bool:
    text = condition.lower()
    if "reserve" in text and signals.reserve_consolidated:
        return True
    return False


def _compute_weights(
    valid_messages: tuple[AgentMessage, ...], signals: _Signals
) -> tuple[WeightApplied, ...]:
    agents_present: list[AgentName] = []
    seen: set[AgentName] = set()
    for m in valid_messages:
        if m.agent not in seen:
            agents_present.append(m.agent)
            seen.add(m.agent)
    if not agents_present:
        return ()

    base = Decimal("1") / Decimal(len(agents_present))
    boost = Decimal("0.2")
    raw: dict[AgentName, Decimal] = {a: base for a in agents_present}
    reasons: dict[AgentName, str] = {a: "baseline" for a in agents_present}

    if signals.low_balance and AgentName.conservative in raw:
        raw[AgentName.conservative] += boost
        reasons[AgentName.conservative] = "low_balance_active"
    if signals.reserve_consolidated and AgentName.investments in raw:
        raw[AgentName.investments] += boost
        reasons[AgentName.investments] = "reserve_consolidated"
    if signals.low_personal and AgentName.quality_of_life in raw:
        raw[AgentName.quality_of_life] += boost
        reasons[AgentName.quality_of_life] = "low_personal_active"
    if signals.marginal_impact:
        for a in agents_present:
            if reasons[a] == "baseline":
                reasons[a] = "marginal_impact"

    total = sum(raw.values(), Decimal("0"))
    normalized = [
        WeightApplied(agent=a, weight=raw[a] / total, reason=reasons[a]) for a in agents_present
    ]
    return tuple(normalized)


def _agent_total_weight(weights: tuple[WeightApplied, ...], agent: AgentName) -> Decimal:
    for w in weights:
        if w.agent is agent:
            return w.weight
    return Decimal("0")


def _stance_winner(
    valid_messages: tuple[AgentMessage, ...],
    weights: tuple[WeightApplied, ...],
    snapshot: Snapshot,
    signals: _Signals,
) -> tuple[Recommendation, Decimal, list[str]]:
    """Return (recommendation, winning_weight, unresolved_conditions)."""
    if not valid_messages:
        return Recommendation.no_recommendation, Decimal("0"), []

    tally: dict[Stance, Decimal] = {}
    unresolved: list[str] = []
    for m in valid_messages:
        w = _agent_total_weight(weights, m.agent)
        # In conditional, try to resolve
        stance = m.stance
        if stance is Stance.conditional:
            if all(_resolve_conditional(c, snapshot, signals) for c in m.conditions):
                stance = Stance.favorable
            else:
                for c in m.conditions:
                    if not _resolve_conditional(c, snapshot, signals):
                        unresolved.append(c)
        tally[stance] = tally.get(stance, Decimal("0")) + w

    # Pick winning stance
    winning_stance, winning_weight = max(tally.items(), key=lambda kv: kv[1])

    # Tie detection: if two stances within 0.05 of each other -> proceed_with_conditions
    sorted_tally = sorted(tally.values(), reverse=True)
    is_tie = len(sorted_tally) > 1 and (sorted_tally[0] - sorted_tally[1]) < Decimal("0.05")

    if is_tie:
        return Recommendation.proceed_with_conditions, winning_weight, unresolved

    if winning_stance is Stance.favorable:
        return Recommendation.proceed, winning_weight, unresolved
    if winning_stance is Stance.against:
        return Recommendation.reject, winning_weight, unresolved
    if winning_stance is Stance.conditional:
        return Recommendation.proceed_with_conditions, winning_weight, unresolved
    # need_info or unknown
    return Recommendation.proceed_with_conditions, winning_weight, unresolved


def _compute_confidence(
    n_valid: int,
    winning_weight: Decimal,
    has_critical_caveats: bool,
    t: JudgeThresholds,
) -> Confidence:
    if n_valid <= t.confidence_low_threshold_message_count:
        return Confidence.low
    if has_critical_caveats:
        return Confidence.medium
    if winning_weight >= t.confidence_high_threshold_total_weight:
        return Confidence.high
    return Confidence.medium


def _pending_refute_check(
    r1: tuple[AgentMessage, ...],
    r2: tuple[AgentMessage, ...],
    r3: tuple[AgentMessage, ...],
) -> tuple[AgentName, ...]:
    if not r2 or r3:
        return ()
    r1_by = {m.agent: m for m in r1}
    r2_by = {m.agent: m for m in r2}
    changed = {a for a in r1_by if a in r2_by and r1_by[a].stance != r2_by[a].stance}
    pending: set[AgentName] = set()
    for msg in r2:
        for ref in msg.responds_to:
            if ref.type is ResponseType.refute and ref.agent in changed:
                pending.add(ref.agent)
    return tuple(sorted(pending, key=lambda a: a.value))


class DeterministicJudge:
    def __init__(self, thresholds: JudgeThresholds | None = None) -> None:
        self._t = thresholds or JudgeThresholds()

    def synthesize(
        self,
        *,
        snapshot: Snapshot,
        r1_messages: tuple[AgentMessage, ...],
        r2_messages: tuple[AgentMessage, ...] = (),
        r3_messages: tuple[AgentMessage, ...] = (),
        solo_missing_info: tuple[AggregatedQuestion, ...] = (),
    ) -> Verdict:
        all_messages = r1_messages + r2_messages + r3_messages
        valid = tuple(m for m in all_messages if m.data_used)
        dropped = tuple(m for m in all_messages if not m.data_used)

        signals = _compute_signals(snapshot, self._t)
        weights = _compute_weights(valid, signals)
        recommendation, winning_weight, unresolved = _stance_winner(
            valid, weights, snapshot, signals
        )
        if signals.current_cashflow_deficit_after_purchase:
            if signals.affordable_later:
                recommendation = Recommendation.proceed_with_conditions
            else:
                recommendation = Recommendation.reject

        # arguments_by_agent (preserve order across rounds)
        args_by_agent: dict[AgentName, list[str]] = {}
        for m in valid:
            args_by_agent.setdefault(m.agent, []).extend(m.key_arguments)
        arguments_by_agent = {a: tuple(args) for a, args in args_by_agent.items()}

        # data_cited
        data_set: set[str] = set()
        for m in valid:
            data_set.update(m.data_used)
        if signals.current_cashflow_deficit_after_purchase:
            data_set.add("cashflow_projection")
            data_set.add("affordability_projection")
        data_cited = tuple(sorted(data_set))

        # caveats
        caveats: list[Caveat] = []
        critical_dq = [
            c for c in snapshot.data_quality.caveats if c.field in _CRITICAL_CAVEAT_FIELDS
        ]
        for c in critical_dq:
            caveats.append(Caveat(kind="data_quality", detail=f"{c.field}: {c.reason}"))
        if signals.current_cashflow_deficit_after_purchase:
            monthly_impact = _monthly_purchase_impact(snapshot)
            first_affordable = snapshot.affordability_projection.first_affordable_month
            affordability_window = snapshot.affordability_projection.months[:3]
            if affordability_window:
                min_projected = min(
                    m.projected_balance_before_purchase for m in affordability_window
                )
            else:
                min_projected = min(
                    (m.projected_balance_end for m in snapshot.cashflow_projection.months[:3]),
                    default=Decimal("0"),
                )
            caveats.append(
                Caveat(
                    kind="cashflow_guard",
                    detail=(
                        "projected_balance_negative_after_purchase: "
                        f"monthly_impact={monthly_impact}; "
                        f"min_projected_balance_before_purchase_3m={min_projected}; "
                        f"first_affordable_month={first_affordable}"
                    ),
                )
            )
        for d in dropped:
            caveats.append(
                Caveat(
                    kind="agent_failure",
                    detail=f"agent={d.agent.value} round={d.round} reason=missing_data_used",
                )
            )
        for q in solo_missing_info:
            agents_str = ",".join(a.value for a in q.requesting_agents)
            caveats.append(
                Caveat(
                    kind="solo_missing_info",
                    detail=f"agent={agents_str} topic={q.topic}",
                )
            )
        for cond in unresolved:
            caveats.append(Caveat(kind="unresolved_conditional", detail=cond))
        pending = _pending_refute_check(r1_messages, r2_messages, r3_messages)
        for agent in pending:
            caveats.append(
                Caveat(
                    kind="pending_refute_after_r2",
                    detail=f"agent={agent.value} stance changed; refute pending; R3 not run",
                )
            )

        # confidence
        has_critical = bool(critical_dq)
        confidence = _compute_confidence(len(valid), winning_weight, has_critical, self._t)

        rationale = self._build_rationale(recommendation, weights, valid)

        return Verdict(
            recommendation=recommendation,
            confidence=confidence,
            rationale=rationale,
            arguments_by_agent=arguments_by_agent,
            data_cited=data_cited,
            weights_applied=weights,
            caveats=tuple(caveats),
        )

    @staticmethod
    def _build_rationale(
        recommendation: Recommendation,
        weights: tuple[WeightApplied, ...],
        valid: tuple[AgentMessage, ...],
    ) -> str:
        if recommendation is Recommendation.no_recommendation:
            return "no valid agent messages with data_used"
        weight_summary = ", ".join(f"{w.agent.value}={w.weight:.2f}({w.reason})" for w in weights)
        return (
            f"recommendation={recommendation.value}; "
            f"valid_messages={len(valid)}; weights=[{weight_summary}]"
        )
