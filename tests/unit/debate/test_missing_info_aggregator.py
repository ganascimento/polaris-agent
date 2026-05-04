from __future__ import annotations

from polaris.debate.domain.agent_message import (
    AgentMessage,
    AgentName,
    Confidence,
    Stance,
)
from polaris.debate.domain.services.missing_info_aggregator import (
    AggregatedQuestion,
    MissingInfoAggregator,
    MissingInfoOutcome,
)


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


def test_no_missing_info_returns_no_missing_info():
    msgs = (
        _msg(AgentName.conservative),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "no_missing_info"
    assert out.pause_question is None
    assert out.solo_requests == ()


def test_single_agent_request_returns_continue_with_caveat():
    msgs = (
        _msg(AgentName.conservative, missing_info=("What is your investment horizon?",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "continue_with_caveat"
    assert len(out.solo_requests) == 1
    assert out.solo_requests[0].requesting_agents == (AgentName.conservative,)


def test_two_agents_same_topic_returns_pause():
    msgs = (
        _msg(AgentName.conservative, missing_info=("What is your investment horizon?",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments, missing_info=("investment horizon",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"
    assert out.pause_question is not None
    assert set(out.pause_question.requesting_agents) == {
        AgentName.conservative,
        AgentName.investments,
    }


def test_three_agents_same_topic_returns_pause_with_three_requesters():
    msgs = (
        _msg(AgentName.conservative, missing_info=("investment horizon",)),
        _msg(AgentName.quality_of_life, missing_info=("horizon for the investment",)),
        _msg(AgentName.investments, missing_info=("the investment horizon",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"
    assert len(out.pause_question.requesting_agents) == 3


def test_normalization_handles_variations():
    msgs = (
        _msg(AgentName.conservative, missing_info=("What is your investment horizon?",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments, missing_info=("investment horizon for the user",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"


def test_normalization_strips_punctuation():
    msgs = (
        _msg(AgentName.conservative, missing_info=("horizon!?",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments, missing_info=("horizon",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"


def test_normalization_lowercase():
    msgs = (
        _msg(AgentName.conservative, missing_info=("HORIZON",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments, missing_info=("horizon",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"


def test_normalization_strips_stopwords():
    msgs = (
        _msg(AgentName.conservative, missing_info=("the horizon of the investment",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments, missing_info=("horizon investment",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"


def test_two_topics_both_with_two_agents_picks_one_deterministic():
    msgs = (
        _msg(
            AgentName.conservative,
            missing_info=("horizon investment", "income monthly stable"),
        ),
        _msg(
            AgentName.quality_of_life,
            missing_info=("horizon investment",),
        ),
        _msg(AgentName.investments, missing_info=("income monthly stable",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"
    # Tie-break alphabetic; "horizon investment" < "income monthly stable"
    assert "horizon" in out.pause_question.topic


def test_pause_takes_priority_over_solo_requests():
    msgs = (
        _msg(AgentName.conservative, missing_info=("horizon",)),
        _msg(AgentName.quality_of_life, missing_info=("solo question only one",)),
        _msg(AgentName.investments, missing_info=("horizon",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"
    assert out.solo_requests == ()


def test_original_phrasings_preserved_in_order():
    msgs = (
        _msg(AgentName.conservative, missing_info=("What is your horizon?",)),
        _msg(AgentName.quality_of_life),
        _msg(AgentName.investments, missing_info=("Tell us your horizon.",)),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "pause"
    assert out.pause_question.original_phrasings == (
        "What is your horizon?",
        "Tell us your horizon.",
    )


def test_message_with_empty_missing_info_ignored():
    msgs = (
        _msg(AgentName.conservative),
        _msg(AgentName.quality_of_life, missing_info=("horizon",)),
        _msg(AgentName.investments),
    )
    out = MissingInfoAggregator().aggregate(msgs)
    assert out.kind == "continue_with_caveat"
    assert isinstance(out, MissingInfoOutcome)
    assert isinstance(out.solo_requests[0], AggregatedQuestion)
