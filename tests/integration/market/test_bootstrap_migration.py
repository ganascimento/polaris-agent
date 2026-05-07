from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from polaris.infra.db.models.market_rate import MarketRateModel


def _select_all(session):
    rows = session.execute(text("SELECT key, value, unit FROM market_rate ORDER BY key")).all()
    return rows


def test_migration_populates_defaults(integration_db_session):
    rows = _select_all(integration_db_session)
    keys = {r[0] for r in rows}
    assert {
        "cdi_yearly",
        "inflation_yearly",
        "selic_yearly",
        "user_benchmark_pct_of_cdi",
    } <= keys
    by_key = {r[0]: (Decimal(str(r[1])), r[2]) for r in rows}
    assert by_key["cdi_yearly"] == (Decimal("11.5000"), "%/year")
    assert by_key["selic_yearly"] == (Decimal("11.7500"), "%/year")
    assert by_key["inflation_yearly"] == (Decimal("4.5000"), "%/year")
    assert by_key["user_benchmark_pct_of_cdi"] == (
        Decimal("100.0000"),
        "pct_of_cdi",
    )


def test_migration_idempotent_on_reupgrade(integration_db_session):
    """Re-running the bootstrap pattern (on_conflict_do_nothing) leaves rows intact."""
    table = MarketRateModel.__table__
    now = datetime.now(UTC)
    for key, value, unit in [
        ("cdi_yearly", Decimal("11.50"), "%/year"),
        ("selic_yearly", Decimal("11.75"), "%/year"),
        ("inflation_yearly", Decimal("4.50"), "%/year"),
        ("user_benchmark_pct_of_cdi", Decimal("100.00"), "pct_of_cdi"),
    ]:
        stmt = (
            sqlite_insert(table)
            .values(key=key, value=value, unit=unit, updated_at=now)
            .on_conflict_do_nothing(index_elements=["key"])
        )
        integration_db_session.execute(stmt)
    integration_db_session.flush()
    rows = _select_all(integration_db_session)
    keys = [r[0] for r in rows]
    assert len(keys) == len(set(keys))
    assert "cdi_yearly" in set(keys)


def test_migration_does_not_overwrite_user_edits(integration_db_session):
    """User edits to a default key survive a re-run of the bootstrap insert."""
    integration_db_session.execute(
        text("UPDATE market_rate SET value = 13.0 WHERE key = 'cdi_yearly'")
    )
    integration_db_session.flush()
    table = MarketRateModel.__table__
    now = datetime.now(UTC)
    stmt = (
        sqlite_insert(table)
        .values(key="cdi_yearly", value=Decimal("11.50"), unit="%/year", updated_at=now)
        .on_conflict_do_nothing(index_elements=["key"])
    )
    integration_db_session.execute(stmt)
    integration_db_session.flush()
    fetched = integration_db_session.execute(
        text("SELECT value FROM market_rate WHERE key = 'cdi_yearly'")
    ).scalar_one()
    assert Decimal(str(fetched)) == Decimal("13.0")
