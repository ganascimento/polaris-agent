"""Migration tests for the 0005_alert_config_bootstrap data migration."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, text

from polaris.alerts.domain.catalog import ALERT_CATALOG
from polaris.infra.db import models  # noqa: F401  (registers all models on Base.metadata)
from polaris.infra.db.base import Base


def _alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@contextmanager
def _temp_db_url() -> Iterator[str]:
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    try:
        yield f"sqlite:///{tmp.name}"
    finally:
        os.unlink(tmp.name)


def test_migration_0005_inserts_12_rows():
    with _temp_db_url() as url:
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url, future=True)
        try:
            with engine.connect() as conn:
                count = conn.execute(text("SELECT count(*) FROM alert_config")).scalar_one()
                assert count == 12

                rows = conn.execute(
                    text("SELECT alert_id, enabled, thresholds FROM alert_config ORDER BY alert_id")
                ).all()
        finally:
            engine.dispose()

    inserted_ids = {r[0] for r in rows}
    assert inserted_ids == {e.alert_id for e in ALERT_CATALOG}
    for r in rows:
        assert int(r[1]) == 1  # enabled


def test_migration_0005_thresholds_match_catalog():
    import json

    with _temp_db_url() as url:
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url, future=True)
        try:
            with engine.connect() as conn:
                rows = conn.execute(text("SELECT alert_id, thresholds FROM alert_config")).all()
        finally:
            engine.dispose()

    by_id: dict[str, object] = {}
    for alert_id, raw in rows:
        by_id[alert_id] = json.loads(raw) if raw is not None else None

    for entry in ALERT_CATALOG:
        assert by_id[entry.alert_id] == entry.default_thresholds, entry.alert_id


def test_migration_0005_downgrade_removes_12_rows():
    with _temp_db_url() as url:
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0004")

        engine = create_engine(url, future=True)
        try:
            with engine.connect() as conn:
                count = conn.execute(text("SELECT count(*) FROM alert_config")).scalar_one()
                assert count == 0
        finally:
            engine.dispose()


def test_migration_0005_downgrade_only_removes_canonical_ids():
    """If a user (or future migration) added an extra alert row beyond the
    canonical 12, downgrade -1 must NOT touch it."""
    with _temp_db_url() as url:
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url, future=True)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO alert_config "
                        "(alert_id, enabled, thresholds, updated_at) "
                        "VALUES ('user_custom', 1, NULL, CURRENT_TIMESTAMP)"
                    )
                )
        finally:
            engine.dispose()

        command.downgrade(cfg, "0004")

        engine = create_engine(url, future=True)
        try:
            with engine.connect() as conn:
                ids = [r[0] for r in conn.execute(text("SELECT alert_id FROM alert_config")).all()]
        finally:
            engine.dispose()

    assert ids == ["user_custom"]


def test_alembic_drift_after_0005():
    with _temp_db_url() as url:
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url, future=True)
        try:
            with engine.connect() as conn:
                ctx = MigrationContext.configure(
                    conn,
                    opts={"render_as_batch": True, "compare_type": True},
                )
                diff = compare_metadata(ctx, Base.metadata)
        finally:
            engine.dispose()

    assert diff == [], f"Schema drift detected after 0005: {diff}"


def test_migration_0005_does_not_import_domain_catalog():
    """Data migrations must inline frozen-in-time data, not import from domain
    code that may evolve independently."""
    import pathlib

    path = pathlib.Path("migrations/versions/0005_alert_config_bootstrap.py")
    if not path.exists():
        pytest.skip("0005 migration not yet created")
    source = path.read_text()
    assert "polaris.alerts" not in source, (
        "migration 0005 must not import from polaris.alerts (data migration "
        "pattern: data is frozen-in-time inline)"
    )
