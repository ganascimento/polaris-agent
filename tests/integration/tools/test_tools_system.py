"""Integration tests for polaris.tools.system new handlers (feature 39).

Existing market_rate tools (`get_market_rates`, `update_market_rate`) come from
feature 66 and are not re-tested here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.llm.budget import _reset_for_tests as _reset_budget_gate
from polaris.llm.domain.llm_config import LLMConfig
from polaris.llm.repository import LLMConfigRepository
from polaris.tools._schemas.system import (
    GetLlmConfigInput,
    GetLlmStatsInput,
    GetLocaleInput,
    GetSystemStatusInput,
    SetLocaleInput,
)
from polaris.tools.envelope import ResultCode
from polaris.tools.system import (
    _get_llm_config,
    _get_llm_stats,
    _get_locale,
    _get_system_status,
    _set_locale,
)


def test_get_locale_returns_default(cli_db):
    result = _get_locale(GetLocaleInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["locale"] in {"pt-BR", "en-US"}


def test_set_locale_persists(cli_db):
    result = _set_locale(SetLocaleInput(locale="en-US"))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["locale"] == "en-US"

    result2 = _get_locale(GetLocaleInput())
    assert result2.to_dict()["data"]["locale"] == "en-US"


def test_get_llm_config_with_existing(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        repo = LLMConfigRepository(session)
        repo.save(
            LLMConfig(
                id=1,
                provider=LLMProvider.anthropic,
                model="claude-3-5-sonnet",
                api_key="secret-key-do-not-leak",
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()
    result = _get_llm_config(GetLlmConfigInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["provider"] == "anthropic"
    assert d["data"]["model"] == "claude-3-5-sonnet"
    assert d["data"]["api_key_status"] == "set"
    # API key never leaks
    assert "api_key" not in d["data"]
    assert "secret-key-do-not-leak" not in str(d)


def test_get_llm_stats_empty(cli_db):
    _reset_budget_gate()
    result = _get_llm_stats(GetLlmStatsInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["call_count"] == 0
    assert d["data"]["error_count"] == 0
    assert d["data"]["total_input_tokens"] == 0
    assert d["data"]["by_role"] == {}
    assert "budget" in d["data"]
    assert "spent_usd" in d["data"]["budget"]


def test_get_llm_stats_with_records(cli_db):
    engine, _ = cli_db
    _reset_budget_gate()
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        for role, in_t, out_t, cost in [
            ("agent_conservative", 100, 50, "0.05"),
            ("agent_quality_of_life", 150, 60, "0.07"),
            ("agent_conservative", 200, 80, "0.10"),
        ]:
            session.add(
                LLMUsageModel(
                    function_role=role,
                    provider="anthropic",
                    model="claude-3",
                    input_tokens=in_t,
                    output_tokens=out_t,
                    cost_estimate=Decimal(cost),
                    timestamp=now,
                )
            )
        session.commit()
    result = _get_llm_stats(GetLlmStatsInput())
    d = result.to_dict()
    assert d["data"]["call_count"] == 3
    assert d["data"]["total_input_tokens"] == 450
    assert d["data"]["by_role"]["agent_conservative"]["calls"] == 2
    assert d["data"]["by_model"]["claude-3"]["calls"] == 3


def test_get_llm_stats_with_specific_month(cli_db):
    result = _get_llm_stats(GetLlmStatsInput(reference_month="2026-04"))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["reference_month"] == "2026-04"


def test_get_system_status_returns_basic_info(cli_db):
    engine, _ = cli_db
    with Session(engine) as session:
        LLMConfigRepository(session).save(
            LLMConfig(
                id=1,
                provider=LLMProvider.anthropic,
                model="claude-3-5-sonnet",
                api_key="x",
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()
    result = _get_system_status(GetSystemStatusInput())
    d = result.to_dict()
    assert d["ok"] is True
    assert "now" in d["data"]
    assert "locale" in d["data"]
    assert d["data"]["llm_provider"] == "anthropic"
    assert d["data"]["llm_model"] == "claude-3-5-sonnet"


def test_set_locale_invalid_returns_invalid_args(cli_db):
    """SetLocaleInput already rejects via Pydantic, but service-level fallback path."""
    # Pydantic would catch en-XX; build a SetLocaleInput.model_construct to bypass:
    bad = SetLocaleInput.model_construct(locale="es-ES")
    result = _set_locale(bad)
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


# ---- Tool group registration ----


def test_system_group_registered_with_seven_tools():
    from polaris.tools.registry import get_group

    g = get_group("system")
    assert g is not None
    tools = g.get_tools(None)
    names = {t.name for t in tools}
    assert names == {
        "get_locale",
        "set_locale",
        "get_llm_config",
        "get_llm_stats",
        "get_market_rates",
        "update_market_rate",
        "get_system_status",
    }


# ---- Unit tests for usage_stats helper ----


def test_aggregate_for_month_zero_when_empty(cli_db):
    from polaris.llm.usage_stats import aggregate_for_month

    engine, _ = cli_db
    with Session(engine) as session:
        result = aggregate_for_month(session)
    assert result["call_count"] == 0
    assert result["total_cost_usd"] == "0"


def test_aggregate_for_month_groups_by_role_and_model(cli_db):
    from polaris.llm.usage_stats import aggregate_for_month

    engine, _ = cli_db
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        session.add_all(
            [
                LLMUsageModel(
                    function_role="r1",
                    provider="anthropic",
                    model="m1",
                    input_tokens=10,
                    output_tokens=20,
                    cost_estimate=Decimal("0.10"),
                    timestamp=now,
                ),
                LLMUsageModel(
                    function_role="r2",
                    provider="openai",
                    model="m2",
                    input_tokens=5,
                    output_tokens=15,
                    cost_estimate=Decimal("0.05"),
                    timestamp=now,
                ),
            ]
        )
        session.commit()
        result = aggregate_for_month(session)
    assert result["by_role"] == {
        "r1": {"calls": 1, "cost": "0.1"},
        "r2": {"calls": 1, "cost": "0.05"},
    }
    assert "m1" in result["by_model"]
    assert "m2" in result["by_model"]


def test_aggregate_for_month_counts_errors(cli_db):
    from polaris.llm.usage_stats import aggregate_for_month

    engine, _ = cli_db
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        session.add(
            LLMUsageModel(
                function_role="r",
                provider="p",
                model="m",
                input_tokens=0,
                output_tokens=0,
                cost_estimate=Decimal("0"),
                timestamp=now,
                error="rate_limit",
            )
        )
        session.commit()
        result = aggregate_for_month(session)
    assert result["error_count"] == 1
