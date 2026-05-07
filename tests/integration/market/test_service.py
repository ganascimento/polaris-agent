from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from polaris.infra.db.models.market_rate import MarketRateModel
from polaris.market.domain.exceptions import (
    InvalidMarketRateValueError,
    UnknownMarketRateError,
)
from polaris.market.repository import MarketRateRepository
from polaris.market.service import MarketRateService

NOW = datetime(2020, 1, 1, 12, 0, tzinfo=UTC)


def _clear(session):
    session.query(MarketRateModel).delete()
    session.flush()


def test_update_rate_unknown_key_raises(integration_db_session):
    _clear(integration_db_session)
    with pytest.raises(UnknownMarketRateError):
        MarketRateService(integration_db_session).update_rate("foo", Decimal("5"))


def test_update_rate_zero_raises(integration_db_session):
    _clear(integration_db_session)
    with pytest.raises(InvalidMarketRateValueError):
        MarketRateService(integration_db_session).update_rate("cdi_yearly", Decimal("0"))


def test_update_rate_negative_raises(integration_db_session):
    _clear(integration_db_session)
    with pytest.raises(InvalidMarketRateValueError):
        MarketRateService(integration_db_session).update_rate("cdi_yearly", Decimal("-1"))


def test_update_rate_known_key_updates_value_and_timestamp(integration_db_session):
    _clear(integration_db_session)
    service = MarketRateService(integration_db_session)
    service.bootstrap_defaults(now=NOW)
    repo = MarketRateRepository(integration_db_session)
    original = repo.get("cdi_yearly")
    assert original is not None
    time.sleep(0.01)
    updated = service.update_rate("cdi_yearly", Decimal("13.0"))
    assert updated.value == Decimal("13.0")
    # SQLite stores naive datetime; compare both as naive UTC.
    a = updated.updated_at.replace(tzinfo=None)
    b = original.updated_at.replace(tzinfo=None)
    assert a >= b


def test_update_rate_preserves_unit(integration_db_session):
    _clear(integration_db_session)
    service = MarketRateService(integration_db_session)
    service.bootstrap_defaults(now=NOW)
    updated = service.update_rate("cdi_yearly", Decimal("12"))
    assert updated.unit == "%/year"


def test_bootstrap_defaults_idempotent(integration_db_session):
    _clear(integration_db_session)
    service = MarketRateService(integration_db_session)
    service.bootstrap_defaults(now=NOW)
    service.bootstrap_defaults(now=NOW)
    rates = service.list_all()
    assert len(rates) == 4


def test_bootstrap_does_not_overwrite_user_edits(integration_db_session):
    _clear(integration_db_session)
    service = MarketRateService(integration_db_session)
    service.bootstrap_defaults(now=NOW)
    service.update_rate("cdi_yearly", Decimal("13.0"))
    service.bootstrap_defaults(now=NOW)
    repo = MarketRateRepository(integration_db_session)
    assert repo.get("cdi_yearly").value == Decimal("13.0")
