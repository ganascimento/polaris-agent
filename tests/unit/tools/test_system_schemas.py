from __future__ import annotations

import pytest
from pydantic import ValidationError

from polaris.tools._schemas.system import (
    GetLlmConfigInput,
    GetLlmStatsInput,
    GetLocaleInput,
    GetSystemStatusInput,
    SetLocaleInput,
)


def test_get_locale_input_empty():
    GetLocaleInput()


def test_set_locale_input_valid():
    SetLocaleInput(locale="pt-BR")
    SetLocaleInput(locale="en-US")


def test_set_locale_input_rejects_unsupported():
    with pytest.raises(ValidationError):
        SetLocaleInput(locale="es-ES")


def test_set_locale_input_extra_forbid():
    with pytest.raises(ValidationError):
        SetLocaleInput.model_validate({"locale": "pt-BR", "extra": "no"})


def test_get_llm_config_input_empty():
    GetLlmConfigInput()


def test_get_llm_stats_default():
    s = GetLlmStatsInput()
    assert s.reference_month is None


def test_get_llm_stats_valid_month():
    s = GetLlmStatsInput(reference_month="2026-04")
    assert s.reference_month == "2026-04"


def test_get_llm_stats_invalid_month_format():
    with pytest.raises(ValidationError):
        GetLlmStatsInput(reference_month="april")
    with pytest.raises(ValidationError):
        GetLlmStatsInput(reference_month="2026-4")
    with pytest.raises(ValidationError):
        GetLlmStatsInput(reference_month="2026-13")
    with pytest.raises(ValidationError):
        GetLlmStatsInput(reference_month="2026-00")


def test_get_system_status_input_empty():
    GetSystemStatusInput()
