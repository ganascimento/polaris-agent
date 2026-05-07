from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from contextlib import AbstractContextManager
from typing import Any

from loguru import logger
from sqlalchemy.orm import Session

from polaris.debate.agents._base import BaseAgent
from polaris.debate.domain.exceptions import TimeBudgetExceededError
from polaris.debate.repository import DebateSessionRepository
from polaris.debate.service import DebateService
from polaris.debate.timeouts import DebateTimeouts, get_default_timeouts
from polaris.infra.db.enums import DebateStatus

SessionFactory = Callable[[], AbstractContextManager[Session]]


class DebateOrchestrator:
    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        agents: tuple[BaseAgent, ...],
        judge_fn: Callable[[dict], dict[str, Any]],
        formatter_fn: Callable[[dict], str],
        timeouts: DebateTimeouts | None = None,
        checkpointer=None,
    ) -> None:
        self._session_factory = session_factory
        self._agents = agents
        self._judge_fn = judge_fn
        self._formatter_fn = formatter_fn
        self._timeouts = timeouts or get_default_timeouts()
        self._checkpointer = checkpointer

    def run_decision_with_timeout(self, *, debate_id: str) -> dict[str, Any]:
        start = time.perf_counter()
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(self._run_inner, debate_id)
            try:
                return future.result(timeout=self._timeouts.global_deadline_s)
            except FutTimeout as exc:
                future.cancel()
                elapsed = time.perf_counter() - start
                self._mark_abandoned(debate_id)
                logger.warning(
                    "debate {} exceeded global deadline {:.1f}s",
                    debate_id,
                    self._timeouts.global_deadline_s,
                )
                raise TimeBudgetExceededError(
                    elapsed_s=elapsed,
                    deadline_s=self._timeouts.global_deadline_s,
                    last_node=None,
                ) from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _run_inner(self, debate_id: str) -> dict[str, Any]:
        with self._session_factory() as session:
            return DebateService(session).run_decision_graph(
                debate_id=debate_id,
                agents=self._agents,
                judge_fn=self._judge_fn,
                formatter_fn=self._formatter_fn,
                session_factory=self._session_factory,
                checkpointer=self._checkpointer,
                timeouts=self._timeouts,
            )

    def _mark_abandoned(self, debate_id: str) -> None:
        try:
            with self._session_factory() as session:
                repo = DebateSessionRepository(session)
                debate = repo.load(debate_id)
                if debate is None:
                    return
                debate.status = DebateStatus.abandoned
                repo.save(debate)
                session.commit()
        except Exception as exc:
            logger.warning("failed to mark debate {} as abandoned: {}", debate_id, exc)
