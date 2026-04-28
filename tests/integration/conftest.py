import os
import tempfile
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session


def _alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture(scope="session")
def integration_db() -> Iterator[str]:
    os.environ.setdefault("TELEGRAM_BOT_TOKEN", "fake")
    os.environ.setdefault("LLM_API_KEY", "fake")

    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    url = f"sqlite:///{tmp.name}"

    cfg = _alembic_config(url)
    command.upgrade(cfg, "head")

    yield url

    os.unlink(tmp.name)


@pytest.fixture()
def integration_db_engine(integration_db: str) -> Iterator[Engine]:
    engine = create_engine(integration_db, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def integration_db_session(integration_db_engine: Engine) -> Iterator[Session]:
    connection = integration_db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
