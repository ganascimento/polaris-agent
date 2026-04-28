from collections.abc import Sequence
from typing import Any

from sqlalchemy import Row
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ClauseElement

from polaris.db.base import Base


def _normalize_values(values: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(values, dict):
        if not values:
            raise ValueError("values cannot be empty")
        return [values]
    if not values:
        raise ValueError("values cannot be empty")
    rows = list(values)
    first_keys = set(rows[0].keys())
    for row in rows[1:]:
        if set(row.keys()) != first_keys:
            raise ValueError(
                "batch upsert requires all rows to share the same keys; "
                "use multiple calls for heterogeneous rows"
            )
    return rows


def _resolve_update_columns(
    rows: list[dict[str, Any]],
    conflict_columns: Sequence[str],
    update_columns: Sequence[str] | None,
) -> list[str]:
    if update_columns is not None:
        return list(update_columns)
    return [col for col in rows[0].keys() if col not in conflict_columns]


def _validate_columns(
    table: Any,
    conflict_columns: Sequence[str],
    update_columns: Sequence[str],
) -> None:
    table_columns = {col.name for col in table.columns}
    for name in conflict_columns:
        if name not in table_columns:
            raise KeyError(f"conflict column '{name}' not in table '{table.name}'")
    for name in update_columns:
        if name not in table_columns:
            raise KeyError(f"update column '{name}' not in table '{table.name}'")


def upsert(
    session: Session,
    model: type[Base],
    *,
    conflict_columns: Sequence[str],
    values: dict[str, Any] | list[dict[str, Any]],
    update_columns: Sequence[str] | None = None,
    conflict_where: ClauseElement | None = None,
) -> None:
    """Insert-or-update by unique key. Required pattern per schema.md note on unique constraints."""
    if not conflict_columns:
        raise ValueError("conflict_columns cannot be empty")

    rows = _normalize_values(values)
    table = model.__table__
    resolved_update = _resolve_update_columns(rows, conflict_columns, update_columns)
    _validate_columns(table, conflict_columns, resolved_update)

    stmt = sqlite_insert(table).values(rows)
    set_dict = {name: stmt.excluded[name] for name in resolved_update}
    stmt = stmt.on_conflict_do_update(
        index_elements=list(conflict_columns),
        index_where=conflict_where,
        set_=set_dict,
    )
    session.execute(stmt)


def upsert_returning(
    session: Session,
    model: type[Base],
    *,
    conflict_columns: Sequence[str],
    values: dict[str, Any],
    update_columns: Sequence[str] | None = None,
    conflict_where: ClauseElement | None = None,
) -> Row[Any]:
    """Same as upsert but for a single row, returning the persisted record."""
    if not isinstance(values, dict):
        raise ValueError("upsert_returning accepts a single dict, not a list")
    if not values:
        raise ValueError("values cannot be empty")
    if not conflict_columns:
        raise ValueError("conflict_columns cannot be empty")

    table = model.__table__
    resolved_update = _resolve_update_columns([values], conflict_columns, update_columns)
    _validate_columns(table, conflict_columns, resolved_update)

    stmt = sqlite_insert(table).values(values)
    set_dict = {name: stmt.excluded[name] for name in resolved_update}
    stmt = stmt.on_conflict_do_update(
        index_elements=list(conflict_columns),
        index_where=conflict_where,
        set_=set_dict,
    ).returning(*table.columns)
    return session.execute(stmt).one()
