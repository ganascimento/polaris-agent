from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from polaris.infra.db.models.market_rate import MarketRateModel
from polaris.market.domain.market_rate import MarketRate
from polaris.market.repository import MarketRateRepository

NOW = datetime(2026, 5, 4, 12, 0, tzinfo=UTC)


def _clear(session):
    session.query(MarketRateModel).delete()
    session.flush()


def test_upsert_inserts_when_absent(integration_db_session):
    _clear(integration_db_session)
    repo = MarketRateRepository(integration_db_session)
    rate = repo.upsert("cdi_yearly", Decimal("11.5"), unit="%/year", now=NOW)
    assert rate.key == "cdi_yearly"
    assert rate.value == Decimal("11.5")
    fetched = repo.get("cdi_yearly")
    assert fetched is not None
    assert fetched.value == Decimal("11.5")


def test_upsert_updates_when_present(integration_db_session):
    _clear(integration_db_session)
    repo = MarketRateRepository(integration_db_session)
    repo.upsert("cdi_yearly", Decimal("10.0"), unit="%/year", now=NOW)
    later = NOW + timedelta(seconds=60)
    updated = repo.upsert("cdi_yearly", Decimal("13.0"), unit="%/year", now=later)
    assert updated.value == Decimal("13.0")
    assert updated.updated_at.replace(tzinfo=UTC) == later
    fetched = repo.get("cdi_yearly")
    assert fetched.value == Decimal("13.0")


def test_list_all_ordered(integration_db_session):
    _clear(integration_db_session)
    repo = MarketRateRepository(integration_db_session)
    repo.upsert("selic_yearly", Decimal("11.75"), unit="%/year", now=NOW)
    repo.upsert("cdi_yearly", Decimal("11.5"), unit="%/year", now=NOW)
    repo.upsert("inflation_yearly", Decimal("4.5"), unit="%/year", now=NOW)
    keys = [r.key for r in repo.list_all()]
    assert keys == sorted(keys)


def test_get_returns_none_when_absent(integration_db_session):
    _clear(integration_db_session)
    repo = MarketRateRepository(integration_db_session)
    assert repo.get("nope") is None


def test_repository_returns_entity_not_model(integration_db_session):
    _clear(integration_db_session)
    repo = MarketRateRepository(integration_db_session)
    repo.upsert("cdi_yearly", Decimal("11.5"), unit="%/year", now=NOW)
    rate = repo.get("cdi_yearly")
    assert isinstance(rate, MarketRate)
    assert not isinstance(rate, MarketRateModel)


def test_insert_if_absent_does_not_overwrite(integration_db_session):
    _clear(integration_db_session)
    repo = MarketRateRepository(integration_db_session)
    repo.upsert("cdi_yearly", Decimal("11.5"), unit="%/year", now=NOW)
    repo.insert_if_absent("cdi_yearly", Decimal("99.0"), unit="%/year", now=NOW)
    fetched = repo.get("cdi_yearly")
    assert fetched.value == Decimal("11.5")
