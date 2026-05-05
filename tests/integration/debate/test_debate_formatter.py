from __future__ import annotations

import io
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger
from pydantic import ValidationError

from polaris.debate import (
    AgentName,
    Caveat,
    Confidence,
    DebateFormatter,
    Recommendation,
    Verdict,
    WeightApplied,
)
from polaris.debate.formatter.schema import FormattedResponse


def _make_verdict(
    *,
    recommendation: Recommendation = Recommendation.proceed,
    confidence: Confidence = Confidence.medium,
    caveats: tuple[Caveat, ...] = (),
) -> Verdict:
    return Verdict(
        recommendation=recommendation,
        confidence=confidence,
        rationale="test rationale",
        arguments_by_agent={
            AgentName.conservative: ("c arg",),
            AgentName.investments: ("i arg",),
        },
        data_cited=("current_balance", "personal_30d"),
        weights_applied=(
            WeightApplied(agent=AgentName.conservative, weight=Decimal("0.5"), reason="baseline"),
            WeightApplied(agent=AgentName.investments, weight=Decimal("0.5"), reason="baseline"),
        ),
        caveats=caveats,
    )


@pytest.fixture()
def llm_factory():
    chat = MagicMock(name="chat")
    return MagicMock(name="factory", return_value=chat)


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


# ---- LLM call ----


def test_format_calls_llm_with_correct_role(llm_factory):
    verdict = _make_verdict()
    with patch(
        "polaris.debate.formatter.service.structured_output",
        return_value=FormattedResponse(text="Recomendo prosseguir."),
    ):
        DebateFormatter(llm_factory=llm_factory, locale="pt-BR").format(verdict)
    llm_factory.assert_called_once_with(role="debate_formatter")


def test_format_returns_text_from_llm(llm_factory):
    verdict = _make_verdict()
    expected = "Recomendo prosseguir com cautela."
    with patch(
        "polaris.debate.formatter.service.structured_output",
        return_value=FormattedResponse(text=expected),
    ):
        result = DebateFormatter(llm_factory=llm_factory).format(verdict)
    assert result == expected


def test_format_does_not_mutate_verdict(llm_factory):
    verdict = _make_verdict()
    with patch(
        "polaris.debate.formatter.service.structured_output",
        return_value=FormattedResponse(text="ok"),
    ):
        DebateFormatter(llm_factory=llm_factory).format(verdict)
    # Verdict is frozen — equality with a fresh one preserves invariants
    fresh = _make_verdict()
    assert verdict == fresh


def test_format_includes_locale_in_prompt(llm_factory):
    verdict = _make_verdict()
    with patch(
        "polaris.debate.formatter.service.structured_output",
        return_value=FormattedResponse(text="x"),
    ) as mock:
        DebateFormatter(llm_factory=llm_factory, locale="en-US").format(verdict)
    user_content = mock.call_args.args[2][1].content
    assert "en-US" in user_content


def test_format_includes_recommendation_in_prompt(llm_factory):
    verdict = _make_verdict(recommendation=Recommendation.reject)
    with patch(
        "polaris.debate.formatter.service.structured_output",
        return_value=FormattedResponse(text="x"),
    ) as mock:
        DebateFormatter(llm_factory=llm_factory).format(verdict)
    user_content = mock.call_args.args[2][1].content
    assert "reject" in user_content


def test_format_includes_caveats_in_prompt(llm_factory):
    verdict = _make_verdict(
        caveats=(Caveat(kind="data_quality", detail="cashflow_projection: incomplete"),)
    )
    with patch(
        "polaris.debate.formatter.service.structured_output",
        return_value=FormattedResponse(text="x"),
    ) as mock:
        DebateFormatter(llm_factory=llm_factory).format(verdict)
    user_content = mock.call_args.args[2][1].content
    assert "cashflow_projection" in user_content


# ---- Fallback ----


def test_format_falls_back_on_llm_exception(llm_factory, log_sink):
    verdict = _make_verdict()
    with patch(
        "polaris.debate.formatter.service.structured_output",
        side_effect=RuntimeError("boom"),
    ):
        result = DebateFormatter(llm_factory=llm_factory, locale="pt-BR").format(verdict)
    assert isinstance(result, str)
    assert len(result) > 0
    assert "WARNING" in log_sink.getvalue()


def test_format_falls_back_on_validation_error(llm_factory):
    verdict = _make_verdict()

    def _raise(*_a, **_kw):
        FormattedResponse(text="")  # raises ValidationError due to min_length

    with patch("polaris.debate.formatter.service.structured_output", side_effect=_raise):
        try:
            FormattedResponse(text="")
        except ValidationError:
            pass
        result = DebateFormatter(llm_factory=llm_factory, locale="pt-BR").format(verdict)
    assert isinstance(result, str) and len(result) > 0


def test_fallback_pt_br_includes_localized_proceed_text(llm_factory):
    verdict = _make_verdict(recommendation=Recommendation.proceed)
    with patch(
        "polaris.debate.formatter.service.structured_output",
        side_effect=RuntimeError("boom"),
    ):
        result = DebateFormatter(llm_factory=llm_factory, locale="pt-BR").format(verdict)
    assert "prosseguir" in result.lower() or "recomendaria" in result.lower()


def test_fallback_en_us_includes_localized_proceed_text(llm_factory):
    verdict = _make_verdict(recommendation=Recommendation.proceed)
    with patch(
        "polaris.debate.formatter.service.structured_output",
        side_effect=RuntimeError("boom"),
    ):
        result = DebateFormatter(llm_factory=llm_factory, locale="en-US").format(verdict)
    assert "proceed" in result.lower() or "recommend" in result.lower()


def test_fallback_appends_caveats_suffix_when_caveats_exist(llm_factory):
    verdict = _make_verdict(
        caveats=(Caveat(kind="data_quality", detail="cashflow_projection: incomplete"),),
    )
    with patch(
        "polaris.debate.formatter.service.structured_output",
        side_effect=RuntimeError("boom"),
    ):
        result = DebateFormatter(llm_factory=llm_factory, locale="pt-BR").format(verdict)
    assert "cashflow_projection" in result


def test_fallback_no_recommendation_returns_polite_message(llm_factory):
    verdict = _make_verdict(recommendation=Recommendation.no_recommendation)
    with patch(
        "polaris.debate.formatter.service.structured_output",
        side_effect=RuntimeError("boom"),
    ):
        result = DebateFormatter(llm_factory=llm_factory, locale="pt-BR").format(verdict)
    assert isinstance(result, str) and len(result) > 0


# ---- Prompt static checks ----


def test_prompt_is_ascii_english():
    from polaris.debate.formatter.prompt import _FORMATTER_SYSTEM_PROMPT

    assert all(ord(c) < 128 for c in _FORMATTER_SYSTEM_PROMPT)


def test_prompt_mentions_immutable_fields():
    from polaris.debate.formatter.prompt import _FORMATTER_SYSTEM_PROMPT

    for field in ("recommendation", "confidence", "weights_applied", "caveats"):
        assert field in _FORMATTER_SYSTEM_PROMPT


def test_prompt_forbids_emojis_and_decisions():
    from polaris.debate.formatter.prompt import _FORMATTER_SYSTEM_PROMPT

    text = _FORMATTER_SYSTEM_PROMPT.lower()
    assert "no emojis" in text or "no emoji" in text
    assert "must not alter" in text or "do not alter" in text or "not modify" in text
