"""SQLite per-connection PRAGMAs are required for the orchestrator's
concurrent write path: the LangChain UsageCallbackHandler runs in a thread
pool while the tool handler writes to the DB on the main coroutine. Without
WAL + busy_timeout, one of them hits "database is locked"."""

from sqlalchemy import create_engine, event

from polaris.infra.db.engine import _configure_sqlite_connection


def test_configure_sqlite_connection_sets_wal_and_busy_timeout(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'pragma_check.sqlite'}"
    engine = create_engine(db_url, future=True)
    event.listen(engine, "connect", _configure_sqlite_connection)

    with engine.connect() as conn:
        journal_mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
        busy_timeout = conn.exec_driver_sql("PRAGMA busy_timeout").scalar()

    assert journal_mode == "wal"
    assert busy_timeout == 5000
