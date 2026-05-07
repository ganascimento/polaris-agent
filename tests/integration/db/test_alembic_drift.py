import os
import tempfile

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from polaris.infra.db import models  # noqa: F401  (register all models on Base.metadata)
from polaris.infra.db.base import Base


def test_no_drift_between_models_and_migration_head():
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
            assert diff == [], f"Schema drift detected: {diff}"
        finally:
            engine.dispose()
    finally:
        os.unlink(tmp.name)
