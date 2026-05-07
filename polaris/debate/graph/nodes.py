from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from loguru import logger
from sqlalchemy.orm import Session

from polaris.conversation.service import ConversationSessionService
from polaris.debate.agents._base import BaseAgent
from polaris.debate.domain.services._stance_change import detect_stance_change_with_refute
from polaris.debate.mapper import AgentMessageMapper
from polaris.debate.service import DebateService

SessionFactory = Callable[[], AbstractContextManager[Session]]


def make_r1_node(
    *,
    agents: tuple[BaseAgent, ...],
    session_factory: SessionFactory,
    deadline_s: float = 45.0,
):
    def _node(state: dict) -> dict:
        # Skip if r1 already populated (resume case)
        if state.get("r1_messages"):
            return {}
        with session_factory() as session:
            try:
                service = DebateService(session)
                result = service.run_round_1(
                    debate_id=state["debate_id"],
                    agents=agents,
                    deadline_s=deadline_s,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {
            "r1_messages": [AgentMessageMapper.to_json(m) for m in result.messages],
            "status": "running",
        }

    return _node


def make_aggregate_after_r1_node(*, session_factory: SessionFactory):
    def _node(state: dict) -> dict:
        # Skip if already paused or already past aggregation (e.g., r2 populated)
        if state.get("r2_messages"):
            return {}
        if not state.get("r1_messages"):
            # All R1 agents failed — proceed straight to judge
            return {"status": "running"}
        # Resume case: user has provided supplied context → skip re-aggregation
        snapshot = state.get("snapshot") or {}
        usc = snapshot.get("user_supplied_context") or {}
        if usc.get("entries"):
            return {"status": "running"}
        with session_factory() as session:
            try:
                service = DebateService(session)
                conv_svc = ConversationSessionService(session)
                outcome = service.aggregate_after_round_1(
                    debate_id=state["debate_id"], conversation_service=conv_svc
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        if outcome.kind == "pause":
            q = outcome.pause_question
            return {
                "status": "paused_awaiting_user",
                "pending_question": {
                    "topic": q.topic,
                    "requesting_agents": [a.value for a in q.requesting_agents],
                    "original_phrasings": list(q.original_phrasings),
                    "round": 1,
                },
            }
        return {"status": "running"}

    return _node


def make_r2_node(
    *,
    agents: tuple[BaseAgent, ...],
    session_factory: SessionFactory,
    deadline_s: float = 25.0,
):
    def _node(state: dict) -> dict:
        if state.get("r2_messages"):
            return {}
        if not state.get("r1_messages"):
            return {}  # nothing to refute; skip
        with session_factory() as session:
            try:
                service = DebateService(session)
                result = service.run_round_2(
                    debate_id=state["debate_id"],
                    agents=agents,
                    deadline_s=deadline_s,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {
            "r2_messages": [AgentMessageMapper.to_json(m) for m in result.messages],
        }

    return _node


def make_r3_node(
    *,
    agents: tuple[BaseAgent, ...],
    session_factory: SessionFactory,
    deadline_s: float = 25.0,
):
    def _node(state: dict) -> dict:
        if state.get("r3_messages"):
            return {}
        with session_factory() as session:
            try:
                service = DebateService(session)
                result = service.run_round_3(
                    debate_id=state["debate_id"],
                    agents=agents,
                    deadline_s=deadline_s,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        return {
            "r3_messages": [AgentMessageMapper.to_json(m) for m in result.messages],
        }

    return _node


def make_judge_node(judge_fn: Callable[[dict], dict[str, Any]]):
    def _node(state: dict) -> dict:
        verdict_dict = judge_fn(state)
        logger.info(
            "debate.judge_completed id={} recommendation={} confidence={} caveats={}",
            state.get("debate_id"),
            verdict_dict.get("recommendation"),
            verdict_dict.get("confidence"),
            verdict_dict.get("caveats"),
        )
        return {"verdict": verdict_dict}

    return _node


def make_format_node(
    formatter_fn: Callable[[dict], str],
    session_factory: SessionFactory | None = None,
    deadline_s: float = 10.0,
):
    def _node(state: dict) -> dict:
        if "deadline_s" in inspect.signature(formatter_fn).parameters:
            text = formatter_fn(state, deadline_s=deadline_s)
        else:
            text = formatter_fn(state)
        logger.info(
            "debate.format_completed id={} chars={}",
            state.get("debate_id"),
            len(text or ""),
        )
        if session_factory is not None and state.get("verdict") is not None:
            from polaris.debate.repository import DebateSessionRepository

            with session_factory() as session:
                try:
                    repo = DebateSessionRepository(session)
                    debate = repo.load(state["debate_id"])
                    if debate is not None:
                        debate.verdict_data = state["verdict"]
                        repo.save(debate)
                    session.commit()
                except Exception:
                    session.rollback()
                    raise
        return {"formatted_response": text, "status": "completed"}

    return _node


def route_after_aggregate(state: dict) -> str:
    if state.get("status") == "paused_awaiting_user":
        return "pause"
    return "continue"


def route_after_r2(state: dict) -> str:
    r1_dicts = state.get("r1_messages") or []
    r2_dicts = state.get("r2_messages") or []
    r1 = tuple(AgentMessageMapper.from_json(d) for d in r1_dicts)
    r2 = tuple(AgentMessageMapper.from_json(d) for d in r2_dicts)
    if detect_stance_change_with_refute(r1, r2):
        return "r3"
    return "judge"
