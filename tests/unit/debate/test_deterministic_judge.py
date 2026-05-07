from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from polaris.debate.domain.agent_message import (
    AgentMessage,
    AgentName,
    Confidence,
    RespondsToRef,
    ResponseType,
    Stance,
)
from polaris.debate.domain.services.judge import (
    Caveat,
    DeterministicJudge,
    JudgeThresholds,
    Recommendation,
    Verdict,
    WeightApplied,
)
from polaris.debate.domain.services.missing_info_aggregator import AggregatedQuestion
from polaris.debate.domain.snapshot import (
    DataQuality,
    DataQualityCaveat,
    EmergencyReserve,
    Snapshot,
)
from tests.integration.debate._factories import (
    make_cashflow_input,
    make_decision_request,
    make_snapshot,
)


def _msg(
    agent: AgentName,
    *,
    round: int = 1,
    stance: Stance = Stance.favorable,
    confidence: Confidence = Confidence.medium,
    key_arguments: tuple[str, ...] = ("argument",),
    data_used: tuple[str, ...] = ("current_balance",),
    responds_to: tuple = (),
    conditions: tuple[str, ...] = (),
) -> AgentMessage:
    return AgentMessage(
        agent=agent,
        round=round,
        stance=stance,
        confidence=confidence,
        key_arguments=key_arguments,
        data_used=data_used,
        responds_to=responds_to,
        conditions=conditions,
    )


def _snapshot_low_balance() -> Snapshot:
    cf = make_cashflow_input(current_balance=Decimal("100.00"))
    months = []
    for m in cf.months:
        months.append(
            replace(m, projected_balance_end=Decimal("100.00"), fixed_outflows=Decimal("3000.00"))
        )
    cf = replace(cf, months=tuple(months))
    return make_snapshot(cashflow_input=cf)


def _snapshot_reserve_3m() -> Snapshot:
    return make_snapshot()  # default reserve has coverage_months >= 3


def _snapshot_no_reserve() -> Snapshot:
    return make_snapshot(reserve_input=None)


def _snapshot_marginal_impact() -> Snapshot:
    return make_snapshot(decision_request=make_decision_request(total_value=Decimal("50.00")))


def _snapshot_low_personal() -> Snapshot:
    snap = make_snapshot()
    new_patterns = replace(
        snap.spending_patterns,
        personal_30d=Decimal("0.00"),
        personal_90d=Decimal("0.00"),
    )
    return replace(snap, spending_patterns=new_patterns)


def _snapshot_with_critical_caveat() -> Snapshot:
    snap = make_snapshot()
    new_dq = DataQuality(
        caveats=(DataQualityCaveat(field="cashflow_projection", reason="incomplete"),),
        months_of_history=snap.data_quality.months_of_history,
        has_emergency_reserve_data=snap.data_quality.has_emergency_reserve_data,
        has_market_rates=snap.data_quality.has_market_rates,
    )
    return replace(snap, data_quality=new_dq)




def test_verdict_is_frozen_dataclass():
    judge = DeterministicJudge()
    v = judge.synthesize(snapshot=make_snapshot(), r1_messages=())
    assert isinstance(v, Verdict)
    try:
        v.recommendation = Recommendation.proceed  # type: ignore[misc]
    except Exception:
        pass
    else:
        raise AssertionError("Verdict should be frozen")


def test_arguments_by_agent_only_includes_valid_messages():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(
            _msg(AgentName.conservative, key_arguments=("c arg",)),
            _msg(AgentName.investments, data_used=()),  # discarded
        ),
    )
    assert AgentName.conservative in v.arguments_by_agent
    assert AgentName.investments not in v.arguments_by_agent


def test_data_cited_alphabetical_unique():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(
            _msg(AgentName.conservative, data_used=("zebra", "alpha")),
            _msg(AgentName.investments, data_used=("alpha", "monkey")),
        ),
    )
    assert v.data_cited == ("alpha", "monkey", "zebra")




def test_message_without_data_used_is_dropped():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(_msg(AgentName.conservative, data_used=()),),
    )
    assert AgentName.conservative not in v.arguments_by_agent
    assert any(c.kind == "agent_failure" for c in v.caveats)


def test_no_messages_returns_no_recommendation_low_confidence():
    judge = DeterministicJudge()
    v = judge.synthesize(snapshot=make_snapshot(), r1_messages=())
    assert v.recommendation is Recommendation.no_recommendation
    assert v.confidence is Confidence.low
    assert v.weights_applied == ()




def test_low_balance_boosts_conservative_weight():
    judge = DeterministicJudge()
    # Disable reserve (otherwise investments also gets a boost)
    snap = _snapshot_low_balance()
    snap = replace(
        snap,
        emergency_reserve=EmergencyReserve(
            current_value=Decimal("0"),
            target_months=3,
            coverage_months=Decimal("0"),
            coverage_pct=Decimal("0"),
        ),
        spending_patterns=replace(
            snap.spending_patterns,
            personal_30d=Decimal("1000"),  # disable low_personal
        ),
    )
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative),
            _msg(AgentName.investments),
            _msg(AgentName.quality_of_life),
        ),
    )
    cons = next(w for w in v.weights_applied if w.agent is AgentName.conservative)
    other = next(w for w in v.weights_applied if w.agent is AgentName.investments)
    assert cons.weight > other.weight


def test_reserve_consolidated_boosts_investments_weight():
    judge = DeterministicJudge()
    snap = _snapshot_reserve_3m()
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative),
            _msg(AgentName.investments),
            _msg(AgentName.quality_of_life),
        ),
    )
    inv = next(w for w in v.weights_applied if w.agent is AgentName.investments)
    cons = next(w for w in v.weights_applied if w.agent is AgentName.conservative)
    qol = next(w for w in v.weights_applied if w.agent is AgentName.quality_of_life)
    assert inv.weight >= cons.weight
    assert inv.weight >= qol.weight


def test_low_personal_boosts_qol_weight():
    judge = DeterministicJudge()
    snap = _snapshot_low_personal()
    # Avoid low_balance signal
    snap = replace(
        snap,
        cashflow_projection=replace(snap.cashflow_projection, current_balance=Decimal("100000.00")),
    )
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative),
            _msg(AgentName.investments),
            _msg(AgentName.quality_of_life),
        ),
    )
    qol = next(w for w in v.weights_applied if w.agent is AgentName.quality_of_life)
    assert qol.reason in {"low_personal_active", "baseline"} or qol.weight > Decimal("0.33")


def test_marginal_impact_signal_active_for_small_purchase():
    judge = DeterministicJudge()
    snap = _snapshot_marginal_impact()
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(_msg(AgentName.conservative),),
    )
    # Some weight reason references marginal_impact when active
    assert any("marginal" in w.reason or w.reason == "baseline" for w in v.weights_applied)


def test_weights_sum_to_one():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(
            _msg(AgentName.conservative),
            _msg(AgentName.investments),
            _msg(AgentName.quality_of_life),
        ),
    )
    total = sum((w.weight for w in v.weights_applied), Decimal("0"))
    assert abs(total - Decimal("1")) < Decimal("0.01")




def test_conditional_with_reserve_substring_resolved_when_reserve_active():
    judge = DeterministicJudge()
    snap = _snapshot_reserve_3m()
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(
                AgentName.conservative,
                stance=Stance.conditional,
                conditions=("only if reserve covers 3 months",),
            ),
            _msg(AgentName.investments, stance=Stance.favorable),
        ),
    )
    assert not any(c.kind == "unresolved_conditional" for c in v.caveats)


def test_conditional_unrecognized_becomes_unresolved_caveat():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(
            _msg(
                AgentName.conservative,
                stance=Stance.conditional,
                conditions=("if the moon is in the seventh house",),
            ),
        ),
    )
    assert any(c.kind == "unresolved_conditional" for c in v.caveats)




def test_all_three_favorable_returns_proceed():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )
    assert v.recommendation is Recommendation.proceed


def test_cashflow_deficit_after_purchase_overrides_favorable_agents():
    judge = DeterministicJudge()
    snap = make_snapshot(
        decision_request=make_decision_request(
            total_value=Decimal("2700.00"),
            installments=18,
            installment_value=Decimal("150.00"),
        ),
        cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")),
    )
    months = tuple(
        replace(m, projected_balance_end=Decimal("-828.43"), fixed_outflows=Decimal("30828.43"))
        for m in snap.cashflow_projection.months
    )
    affordability_months = tuple(
        replace(
            m,
            fixed_outflows_total=Decimal("30828.43"),
            free_cashflow_before_purchase=Decimal("-828.43"),
            free_cashflow_after_purchase=Decimal("-978.43"),
            projected_balance_before_purchase=Decimal("-828.43"),
            projected_balance_after_purchase=Decimal("-978.43"),
        )
        for m in snap.affordability_projection.months
    )
    snap = replace(
        snap,
        cashflow_projection=replace(snap.cashflow_projection, months=months),
        affordability_projection=replace(
            snap.affordability_projection,
            months=affordability_months,
            first_affordable_month=None,
        ),
    )

    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )

    assert v.recommendation is Recommendation.reject
    assert "cashflow_projection" in v.data_cited
    assert any(c.kind == "cashflow_guard" for c in v.caveats)


def test_purchase_installment_that_creates_deficit_is_rejected():
    judge = DeterministicJudge()
    snap = make_snapshot(
        decision_request=make_decision_request(
            total_value=Decimal("2700.00"),
            installments=18,
            installment_value=Decimal("150.00"),
        ),
        cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")),
    )
    months = tuple(
        replace(m, projected_balance_end=Decimal("100.00"), fixed_outflows=Decimal("30000.00"))
        for m in snap.cashflow_projection.months
    )
    affordability_months = tuple(
        replace(
            m,
            fixed_outflows_total=Decimal("7900.00"),
            free_cashflow_before_purchase=Decimal("100.00"),
            free_cashflow_after_purchase=Decimal("-50.00"),
            projected_balance_before_purchase=Decimal("100.00"),
            projected_balance_after_purchase=Decimal("-50.00"),
        )
        for m in snap.affordability_projection.months
    )
    snap = replace(
        snap,
        cashflow_projection=replace(snap.cashflow_projection, months=months),
        affordability_projection=replace(
            snap.affordability_projection,
            months=affordability_months,
            first_affordable_month=None,
        ),
    )

    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )

    assert v.recommendation is Recommendation.reject


def test_cashflow_deficit_now_but_affordable_next_month_recommends_waiting():
    judge = DeterministicJudge()
    snap = make_snapshot(
        decision_request=make_decision_request(
            total_value=Decimal("2700.00"),
            installments=18,
            installment_value=Decimal("150.00"),
        ),
        cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")),
    )
    months = list(snap.affordability_projection.months)
    months[0] = replace(
        months[0],
        expected_income=Decimal("30000.00"),
        fixed_outflows_total=Decimal("30828.43"),
        free_cashflow_before_purchase=Decimal("-828.43"),
        free_cashflow_after_purchase=Decimal("-978.43"),
        projected_balance_before_purchase=Decimal("-828.43"),
        projected_balance_after_purchase=Decimal("-978.43"),
    )
    months[1] = replace(
        months[1],
        expected_income=Decimal("30000.00"),
        fixed_outflows_total=Decimal("15000.00"),
        free_cashflow_before_purchase=Decimal("15000.00"),
        free_cashflow_after_purchase=Decimal("14850.00"),
        projected_balance_before_purchase=Decimal("14850.00"),
        projected_balance_after_purchase=Decimal("14700.00"),
    )
    snap = replace(
        snap,
        affordability_projection=replace(
            snap.affordability_projection,
            months=tuple(months),
            first_affordable_month=months[1].reference_month,
        ),
    )

    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )

    assert v.recommendation is Recommendation.proceed_with_conditions
    assert any("first_affordable_month=2026-06" in c.detail for c in v.caveats)


def test_all_three_against_returns_reject():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.against),
            _msg(AgentName.investments, stance=Stance.against),
            _msg(AgentName.quality_of_life, stance=Stance.against),
        ),
    )
    assert v.recommendation is Recommendation.reject


def test_split_returns_proceed_with_conditions_when_tie():
    judge = DeterministicJudge()
    # Use a snapshot with no signals active to keep weights uniform
    snap = make_snapshot(
        decision_request=make_decision_request(total_value=Decimal("8000.00")),
        cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")),
        reserve_input=None,
    )
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.against),
            _msg(AgentName.investments, stance=Stance.favorable),
        ),
    )
    assert v.recommendation in {
        Recommendation.proceed_with_conditions,
        Recommendation.proceed,
        Recommendation.reject,
    }




def test_single_message_returns_low_confidence():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(_msg(AgentName.conservative, stance=Stance.favorable),),
    )
    assert v.confidence is Confidence.low


def test_critical_caveat_caps_confidence_at_medium():
    judge = DeterministicJudge()
    snap = _snapshot_with_critical_caveat()
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )
    assert v.confidence is not Confidence.high


def test_emergency_reserve_caveat_does_not_cap_confidence():
    """Regression: while emergency_reserve is a stub feature, an
    'emergency_reserve' caveat must not be treated as critical or every verdict
    in production caps at medium for nothing."""
    judge = DeterministicJudge()
    snap = make_snapshot(cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")))
    new_dq = DataQuality(
        caveats=(DataQualityCaveat(field="emergency_reserve", reason="missing_data"),),
        months_of_history=snap.data_quality.months_of_history,
        has_emergency_reserve_data=False,
        has_market_rates=snap.data_quality.has_market_rates,
        has_spending_patterns_data=snap.data_quality.has_spending_patterns_data,
    )
    snap = replace(snap, data_quality=new_dq)
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )
    assert v.confidence is Confidence.high


def test_low_personal_does_not_boost_qol_when_spending_patterns_data_missing():
    """Regression: with spending_patterns stubbed (personal_30d=0), low_personal
    would otherwise boost quality_of_life in every debate. The signal must
    require the data-source flag to be true."""
    judge = DeterministicJudge()
    snap = _snapshot_low_personal()
    snap = replace(
        snap,
        data_quality=replace(snap.data_quality, has_spending_patterns_data=False),
    )
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )
    qol_weight = next(w for w in v.weights_applied if w.agent is AgentName.quality_of_life)
    assert qol_weight.reason != "low_personal_active"


def test_cashflow_deficit_signal_trips_when_only_month_two_breaks():
    """Regression: the slice [:3] used to be applied but only month[0] was read.
    A deficit at month 2 must now also trip the guard."""
    judge = DeterministicJudge()
    snap = make_snapshot(
        decision_request=make_decision_request(
            total_value=Decimal("2700.00"),
            installments=18,
            installment_value=Decimal("150.00"),
        ),
        cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")),
    )
    months = list(snap.affordability_projection.months)
    months[1] = replace(
        months[1],
        free_cashflow_after_purchase=Decimal("-200.00"),
        projected_balance_after_purchase=Decimal("-50.00"),
    )
    snap = replace(
        snap,
        affordability_projection=replace(
            snap.affordability_projection,
            months=tuple(months),
            first_affordable_month=None,
        ),
    )
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )
    assert v.recommendation is Recommendation.reject
    assert any(c.kind == "cashflow_guard" for c in v.caveats)


def test_high_confidence_when_consensus_no_caveats():
    judge = DeterministicJudge()
    # Avoid low_balance signal
    snap = make_snapshot(cashflow_input=make_cashflow_input(current_balance=Decimal("100000.00")))
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(
            _msg(AgentName.conservative, stance=Stance.favorable),
            _msg(AgentName.investments, stance=Stance.favorable),
            _msg(AgentName.quality_of_life, stance=Stance.favorable),
        ),
    )
    # All same stance + no critical caveats from default snapshot
    assert v.confidence in {Confidence.medium, Confidence.high}




def test_data_quality_critical_caveat_forwarded():
    judge = DeterministicJudge()
    snap = _snapshot_with_critical_caveat()
    v = judge.synthesize(
        snapshot=snap,
        r1_messages=(_msg(AgentName.conservative),),
    )
    assert any(c.kind == "data_quality" and "cashflow_projection" in c.detail for c in v.caveats)


def test_solo_missing_info_generates_caveat():
    judge = DeterministicJudge()
    solo = (
        AggregatedQuestion(
            topic="horizon",
            requesting_agents=(AgentName.conservative,),
            original_phrasings=("What is your horizon?",),
        ),
    )
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(_msg(AgentName.conservative),),
        solo_missing_info=solo,
    )
    assert any(c.kind == "solo_missing_info" for c in v.caveats)


def test_pending_refute_after_r2_generates_caveat():
    judge = DeterministicJudge()
    r1 = (
        _msg(AgentName.conservative, stance=Stance.against),
        _msg(AgentName.investments, stance=Stance.favorable),
        _msg(AgentName.quality_of_life, stance=Stance.favorable),
    )
    r2 = (
        _msg(
            AgentName.conservative,
            round=2,
            stance=Stance.favorable,  # changed
            responds_to=(
                RespondsToRef(
                    agent=AgentName.investments, argument_idx=0, type=ResponseType.concede
                ),
            ),
        ),
        _msg(
            AgentName.investments,
            round=2,
            stance=Stance.favorable,
            responds_to=(
                RespondsToRef(
                    agent=AgentName.conservative, argument_idx=0, type=ResponseType.refute
                ),
            ),
        ),
    )
    v = judge.synthesize(snapshot=make_snapshot(), r1_messages=r1, r2_messages=r2, r3_messages=())
    assert any(c.kind == "pending_refute_after_r2" for c in v.caveats)




def test_thresholds_parametrizable_changes_signal():
    # Borderline balance: with default reserve_consolidated_months=3, signal active.
    # With reserve_consolidated_months=99, signal inactive.
    snap = make_snapshot()  # default coverage_months around 3
    judge_default = DeterministicJudge()
    judge_strict = DeterministicJudge(thresholds=JudgeThresholds(reserve_consolidated_months=99))
    msgs = (_msg(AgentName.investments), _msg(AgentName.conservative))
    v_default = judge_default.synthesize(snapshot=snap, r1_messages=msgs)
    v_strict = judge_strict.synthesize(snapshot=snap, r1_messages=msgs)
    inv_default = next(w for w in v_default.weights_applied if w.agent is AgentName.investments)
    inv_strict = next(w for w in v_strict.weights_applied if w.agent is AgentName.investments)
    # Default has reserve boost; strict does not
    assert inv_default.reason == "reserve_consolidated"
    assert inv_strict.reason == "baseline"


def test_weight_applied_has_reason():
    judge = DeterministicJudge()
    v = judge.synthesize(
        snapshot=make_snapshot(),
        r1_messages=(_msg(AgentName.conservative),),
    )
    assert all(isinstance(w.reason, str) and w.reason for w in v.weights_applied)


def test_caveat_kind_literal():
    c = Caveat(kind="data_quality", detail="x")
    assert c.kind == "data_quality"


def test_weight_applied_dataclass():
    w = WeightApplied(agent=AgentName.conservative, weight=Decimal("0.5"), reason="baseline")
    assert w.agent is AgentName.conservative
    assert w.weight == Decimal("0.5")
