"""Migration / drift tests for the locale_config singleton table.

Phase 1 (TDD red phase): exercise the `0004_locale_config` migration plus the
`LocaleConfigModel` declarative model against an ephemeral SQLite DB upgraded
to head. Tests rely on the existing `integration_db_engine` fixture, which
runs `alembic upgrade head` against a temp DB.
"""

from __future__ import annotations

import os
import tempfile

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from polaris.infra.db import models  # noqa: F401  (registers all models on Base.metadata)
from polaris.infra.db.base import Base


def test_locale_config_table_exists(integration_db_engine):
    table_names = inspect(integration_db_engine).get_table_names()
    assert "locale_config" in table_names


def test_locale_config_singleton_constraint(integration_db_engine):
    # First insert with id=1 must succeed; second must violate the singleton constraint.
    with integration_db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO locale_config (id, locale, updated_at) "
                "VALUES (1, 'pt-BR', CURRENT_TIMESTAMP)"
            )
        )

    with pytest.raises(IntegrityError):
        with integration_db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO locale_config (id, locale, updated_at) "
                    "VALUES (1, 'en-US', CURRENT_TIMESTAMP)"
                )
            )


def test_alembic_drift_after_0004():
    """Schema drift check after the 0004 head migration runs (zero diff)."""
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    url = f"sqlite:///{tmp.name}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    try:
        command.upgrade(cfg, "head")
        engine = create_engine(url, future=True)
        try:
            with engine.connect() as conn:
                ctx = MigrationContext.configure(
                    conn,
                    opts={"render_as_batch": True, "compare_type": True},
                )
                diff = compare_metadata(ctx, Base.metadata)
            assert diff == [], f"Schema drift detected after 0004: {diff}"
        finally:
            engine.dispose()
    finally:
        os.unlink(tmp.name)
