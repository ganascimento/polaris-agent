from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from polaris.debate.agents._base import BaseAgent
from polaris.debate.graph.checkpointer import get_checkpointer
from polaris.debate.graph.nodes import (
    make_aggregate_after_r1_node,
    make_format_node,
    make_judge_node,
    make_r1_node,
    make_r2_node,
    make_r3_node,
    route_after_aggregate,
    route_after_r2,
)
from polaris.debate.graph.state import DebateGraphState
from polaris.debate.timeouts import DebateTimeouts, get_default_timeouts

SessionFactory = Callable[[], AbstractContextManager[Session]]


def build_debate_graph(
    *,
    agents: tuple[BaseAgent, ...],
    session_factory: SessionFactory,
    judge_fn: Callable[[dict], dict[str, Any]],
    formatter_fn: Callable[[dict], str],
    checkpointer: BaseCheckpointSaver | None = None,
    timeouts: DebateTimeouts | None = None,
):
    effective_timeouts = timeouts or get_default_timeouts()
    graph = StateGraph(DebateGraphState)
    graph.add_node(
        "r1",
        make_r1_node(
            agents=agents,
            session_factory=session_factory,
            deadline_s=effective_timeouts.r1_total_s,
        ),
    )
    graph.add_node(
        "aggregate_after_r1",
        make_aggregate_after_r1_node(session_factory=session_factory),
    )
    graph.add_node(
        "r2",
        make_r2_node(
            agents=agents,
            session_factory=session_factory,
            deadline_s=effective_timeouts.r2_per_agent_s,
        ),
    )
    graph.add_node(
        "r3",
        make_r3_node(
            agents=agents,
            session_factory=session_factory,
            deadline_s=effective_timeouts.r3_per_agent_s,
        ),
    )
    graph.add_node("judge", make_judge_node(judge_fn))
    graph.add_node(
        "format",
        make_format_node(
            formatter_fn,
            session_factory=session_factory,
            deadline_s=effective_timeouts.formatter_s,
        ),
    )

    graph.set_entry_point("r1")
    graph.add_edge("r1", "aggregate_after_r1")
    graph.add_conditional_edges(
        "aggregate_after_r1",
        route_after_aggregate,
        {"pause": END, "continue": "r2"},
    )
    graph.add_conditional_edges(
        "r2",
        route_after_r2,
        {"r3": "r3", "judge": "judge"},
    )
    graph.add_edge("r3", "judge")
    graph.add_edge("judge", "format")
    graph.add_edge("format", END)

    return graph.compile(checkpointer=checkpointer or get_checkpointer())
