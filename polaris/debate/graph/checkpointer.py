from __future__ import annotations

import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver

from polaris.infra.config import get_settings

_singleton: dict[str, SqliteSaver] = {}


def _resolve_default_db_path() -> str:
    url = get_settings().database_url
    # Format: sqlite:///<path>
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///") :]
    return url


def get_checkpointer(db_path: str | None = None) -> SqliteSaver:
    path = db_path or _resolve_default_db_path()
    if path in _singleton:
        return _singleton[path]
    conn = sqlite3.connect(path, check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    _singleton[path] = saver
    return saver


def _clear_singleton_for_test() -> None:
    for saver in _singleton.values():
        try:
            saver.conn.close()
        except Exception:
            pass
    _singleton.clear()
