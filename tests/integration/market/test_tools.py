from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from polaris.tools._schemas.market import (
    GetMarketRatesInput,
    UpdateMarketRateInput,
)
from polaris.tools.envelope import ResultCode
from polaris.tools.system import (
    _get_market_rates,
    _update_market_rate,
    get_tools,
)


@pytest.fixture(autouse=True)
def _patch_engine(cli_db, monkeypatch):
    _, fake_get_session = cli_db
    monkeypatch.setattr("polaris.tools.system._engine_module.get_session", fake_get_session)
    yield


def test_get_market_rates_in_system_group():
    tools = get_tools()
    names = {t.name for t in tools}
    assert "get_market_rates" in names
    assert "update_market_rate" in names


def test_get_market_rates_returns_4_entries(cli_db):
    result = _get_market_rates(GetMarketRatesInput())
    payload = result.to_dict()
    assert payload["ok"] is True
    rates = payload["data"]["rates"]
    assert len(rates) == 4
    keys = {r["key"] for r in rates}
    assert keys == {
        "cdi_yearly",
        "selic_yearly",
        "inflation_yearly",
        "user_benchmark_pct_of_cdi",
    }
    for entry in rates:
        assert "value" in entry
        assert isinstance(entry["value"], str)
        assert "unit" in entry
        assert "updated_at" in entry


def test_update_market_rate_unknown_key(cli_db):
    result = _update_market_rate(UpdateMarketRateInput(key="foo", value=Decimal("5")))
    payload = result.to_dict()
    assert payload["ok"] is False
    assert payload["error"]["code"] == ResultCode.not_found.value
    assert "cdi_yearly" in payload["error"]["retry_hint"]


def test_update_market_rate_invalid_value_pydantic_zero():
    with pytest.raises(ValidationError):
        UpdateMarketRateInput(key="cdi_yearly", value=Decimal("0"))


def test_update_market_rate_invalid_value_pydantic_negative():
    with pytest.raises(ValidationError):
        UpdateMarketRateInput(key="cdi_yearly", value=Decimal("-1"))


def test_update_market_rate_success(cli_db):
    result = _update_market_rate(UpdateMarketRateInput(key="cdi_yearly", value=Decimal("13")))
    payload = result.to_dict()
    assert payload["ok"] is True
    assert payload["data"]["key"] == "cdi_yearly"
    assert Decimal(payload["data"]["value"]) == Decimal("13")
    assert payload["data"]["unit"] == "%/year"

    engine, fake_get_session = cli_db
    with fake_get_session() as session:
        value = session.execute(
            text("SELECT value FROM market_rate WHERE key = 'cdi_yearly'")
        ).scalar_one()
    assert Decimal(str(value)) == Decimal("13")


def test_update_market_rate_accepts_string_value():
    args = UpdateMarketRateInput(key="cdi_yearly", value="12.5")  # type: ignore[arg-type]
    assert args.value == Decimal("12.5")
