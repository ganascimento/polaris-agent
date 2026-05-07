from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from polaris.infra.config import get_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _configure_sqlite_connection(dbapi_conn, _record) -> None:
    """Apply per-connection PRAGMAs needed for concurrent writes.

    journal_mode=WAL: readers don't block writers; one writer at a time. Without
    this, a long-running read transaction blocks every writer.

    busy_timeout=5000: when a competing write hits the writer lock, wait up to
    5s instead of failing immediately with "database is locked". Required
    because LangChain runs sync callbacks (UsageCallbackHandler) in a thread
    pool, so the callback's INSERT into llm_usage races with the tool's INSERT
    into its own table.
    """
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(
            get_settings().database_url,
            future=True,
            connect_args={"check_same_thread": False},
        )
        if _engine.dialect.name == "sqlite":
            event.listen(_engine, "connect", _configure_sqlite_connection)
    return _engine


def _get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    return _session_factory


@contextmanager
def get_session() -> Iterator[Session]:
    session = _get_session_factory()()
    try:
        yield session
    finally:
        session.close()
