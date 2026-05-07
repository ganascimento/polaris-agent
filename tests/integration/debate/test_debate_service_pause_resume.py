from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session

from polaris.conversation.service import ConversationSessionService
from polaris.debate import (
    AgentMessageMapper,
    AgentName,
    DebateService,
    DebateSessionRepository,
)
from polaris.debate.domain.agent_message import (
    AgentMessage,
    Confidence,
    Stance,
)
from polaris.infra.db.enums import ConversationState, DebateStatus
from tests.integration.debate._factories import make_snapshot


def _msg(agent: AgentName, missing_info: tuple[str, ...] = ()) -> AgentMessage:
    return AgentMessage(
        agent=agent,
        round=1,
        stance=Stance.need_info if missing_info else Stance.favorable,
        confidence=Confidence.medium,
        key_arguments=("a",),
        data_used=("current_balance",),
        missing_info=missing_info,
    )


def _create_debate_with_r1(session: Session, *, missing: dict) -> str:
    repo = DebateSessionRepository(session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    msgs = (
        _msg(AgentName.conservative, missing_info=tuple(missing.get("conservative", ()))),
        _msg(AgentName.quality_of_life, missing_info=tuple(missing.get("quality_of_life", ()))),
        _msg(AgentName.investments, missing_info=tuple(missing.get("investments", ()))),
    )
    debate.r1_messages = [AgentMessageMapper.to_json(m) for m in msgs]
    repo.save(debate)
    session.commit()
    return debate.id


def test_aggregate_after_round_1_pauses_when_two_agents_match(integration_db_session: Session):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    outcome = service.aggregate_after_round_1(debate_id=debate_id, conversation_service=conv_svc)
    integration_db_session.commit()
    assert outcome.kind == "pause"
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded.status == DebateStatus.paused_awaiting_user
    assert loaded.pending_question is not None
    assert "topic" in loaded.pending_question
    assert "requesting_agents" in loaded.pending_question


def test_aggregate_after_round_1_does_not_pause_with_solo_request(integration_db_session: Session):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={"conservative": ["investment horizon"]},
    )
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    outcome = service.aggregate_after_round_1(debate_id=debate_id, conversation_service=conv_svc)
    integration_db_session.commit()
    assert outcome.kind == "continue_with_caveat"
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded.status == DebateStatus.running
    assert loaded.pending_question is None


def test_aggregate_after_round_1_persists_pending_question(integration_db_session: Session):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    DebateService(integration_db_session).aggregate_after_round_1(
        debate_id=debate_id, conversation_service=conv_svc
    )
    integration_db_session.commit()
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    pq = loaded.pending_question
    assert isinstance(pq, dict)
    assert pq["round"] == 1
    assert "investment horizon" in pq["original_phrasings"][0].lower()


def test_aggregate_after_round_1_sets_conversation_state_to_awaiting_debate_answer(
    integration_db_session: Session,
):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    DebateService(integration_db_session).aggregate_after_round_1(
        debate_id=debate_id, conversation_service=conv_svc
    )
    integration_db_session.commit()
    conv = conv_svc.find_active_state(42, now=datetime.now(UTC))
    assert conv is not None
    assert conv.state == ConversationState.awaiting_debate_answer
    assert conv.state_payload == {"debate_id": debate_id}


def test_aggregate_after_round_1_abandons_other_paused_debates_for_same_user(
    integration_db_session: Session,
):
    repo = DebateSessionRepository(integration_db_session)
    # Create two pre-existing paused debates for user 42 by mutating status directly
    older_a = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    older_a.status = DebateStatus.paused_awaiting_user
    older_a.pending_question = {
        "topic": "x",
        "requesting_agents": [],
        "original_phrasings": [],
        "round": 1,
    }
    repo.save(older_a)
    integration_db_session.commit()

    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    DebateService(integration_db_session).aggregate_after_round_1(
        debate_id=debate_id, conversation_service=conv_svc
    )
    integration_db_session.commit()

    loaded_old = repo.load(older_a.id)
    loaded_new = repo.load(debate_id)
    assert loaded_old.status == DebateStatus.abandoned
    assert loaded_new.status == DebateStatus.paused_awaiting_user


def test_aggregate_after_round_1_raises_when_r1_missing(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    integration_db_session.commit()
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    with pytest.raises(ValueError):
        service.aggregate_after_round_1(debate_id=debate.id, conversation_service=conv_svc)


def test_resume_with_user_answer_injects_into_user_context(integration_db_session: Session):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    service.aggregate_after_round_1(debate_id=debate_id, conversation_service=conv_svc)
    integration_db_session.commit()

    service.resume_with_user_answer(
        debate_id=debate_id, answer="5 years", conversation_service=conv_svc
    )
    integration_db_session.commit()

    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded.status == DebateStatus.running
    assert loaded.pending_question is None
    entries = loaded.snapshot.user_supplied_context.entries
    assert len(entries) == 1
    assert entries[0][1] == "5 years"


def test_resume_with_user_answer_resets_conversation_to_idle(integration_db_session: Session):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    service.aggregate_after_round_1(debate_id=debate_id, conversation_service=conv_svc)
    integration_db_session.commit()

    service.resume_with_user_answer(
        debate_id=debate_id, answer="5 years", conversation_service=conv_svc
    )
    integration_db_session.commit()

    conv = conv_svc.find_active_state(42, now=datetime.now(UTC))
    assert conv is None  # idle = not active


def test_resume_with_user_answer_raises_when_not_paused(integration_db_session: Session):
    repo = DebateSessionRepository(integration_db_session)
    debate = repo.create_with_snapshot(telegram_user_id=42, snapshot=make_snapshot())
    integration_db_session.commit()
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    with pytest.raises(ValueError):
        service.resume_with_user_answer(
            debate_id=debate.id, answer="x", conversation_service=conv_svc
        )


def test_resume_with_user_answer_preserves_original_snapshot_fields(
    integration_db_session: Session,
):
    debate_id = _create_debate_with_r1(
        integration_db_session,
        missing={
            "conservative": ["investment horizon"],
            "investments": ["investment horizon"],
        },
    )
    conv_svc = ConversationSessionService(integration_db_session)
    service = DebateService(integration_db_session)
    pre_snapshot = DebateSessionRepository(integration_db_session).load(debate_id).snapshot
    service.aggregate_after_round_1(debate_id=debate_id, conversation_service=conv_svc)
    integration_db_session.commit()
    service.resume_with_user_answer(
        debate_id=debate_id, answer="5 years", conversation_service=conv_svc
    )
    integration_db_session.commit()
    loaded = DebateSessionRepository(integration_db_session).load(debate_id)
    assert loaded.snapshot.decision_request == pre_snapshot.decision_request
    assert loaded.snapshot.cashflow_projection == pre_snapshot.cashflow_projection
    assert loaded.snapshot.market_assumptions == pre_snapshot.market_assumptions
