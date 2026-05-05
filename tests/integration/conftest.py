import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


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


@pytest.fixture()
def cli_db(tmp_path, monkeypatch):
    """Fresh DB for CLI / gateway tests where get_session must be re-targeted.

    Returns (engine, fake_get_session_ctx). Pings DATA_DIR to tmp_path,
    runs alembic upgrade head against tmp DB, and patches get_session in
    polaris.db.engine, polaris.bot.gateway, and polaris.cli.users.
    """
    db_path = tmp_path / "polaris.sqlite"
    url = f"sqlite:///{db_path}"

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from polaris.config import get_settings

    get_settings.cache_clear()

    from polaris.llm.budget import _reset_for_tests as _reset_budget

    _reset_budget()

    cfg = _alembic_config(url)
    command.upgrade(cfg, "head")

    engine = create_engine(url, future=True, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)

    @contextmanager
    def fake_get_session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr("polaris.db.engine.get_session", fake_get_session)
    monkeypatch.setattr("polaris.bot.gateway.get_session", fake_get_session)
    monkeypatch.setattr("polaris.cli.users.get_session", fake_get_session)
    monkeypatch.setattr("polaris.cli.llm.get_session", fake_get_session)
    monkeypatch.setattr("polaris.cli.config.get_session", fake_get_session)
    monkeypatch.setattr("polaris.llm.factory.get_session", fake_get_session)
    monkeypatch.setattr("polaris.llm.budget.get_session", fake_get_session)
    monkeypatch.setattr("polaris.llm.usage_callback.get_session", fake_get_session)
    try:
        import polaris.cli.stats  # noqa: F401

        monkeypatch.setattr("polaris.cli.stats.get_session", fake_get_session)
    except ModuleNotFoundError:
        pass

    from polaris.i18n.translator import invalidate_current_locale

    invalidate_current_locale()

    yield engine, fake_get_session

    engine.dispose()
    get_settings.cache_clear()
    _reset_budget()
    invalidate_current_locale()
