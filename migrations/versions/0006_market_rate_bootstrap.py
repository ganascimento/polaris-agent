"""market_rate defaults bootstrap

Revision ID: 0006
Revises: 0005
Create Date: 2026-05-04
"""

from datetime import UTC, datetime
from decimal import Decimal

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None


# Kept in sync with polaris/market/domain/catalog.py::DEFAULT_VALUES
_DEFAULTS: list[tuple[str, Decimal, str]] = [
    ("cdi_yearly", Decimal("11.50"), "%/year"),
    ("inflation_yearly", Decimal("4.50"), "%/year"),
    ("selic_yearly", Decimal("11.75"), "%/year"),
    ("user_benchmark_pct_of_cdi", Decimal("100.00"), "pct_of_cdi"),
]


def upgrade() -> None:
    table = sa.table(
        "market_rate",
        sa.column("key", sa.String),
        sa.column("value", sa.Numeric(14, 4)),
        sa.column("unit", sa.String),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(UTC)
    for key, value, unit in _DEFAULTS:
        stmt = (
            sqlite_insert(table)
            .values(key=key, value=value, unit=unit, updated_at=now)
            .on_conflict_do_nothing(index_elements=["key"])
        )
        op.execute(stmt)


def downgrade() -> None:
    placeholders = ", ".join(f"'{key}'" for key, _, _ in _DEFAULTS)
    op.execute(f"DELETE FROM market_rate WHERE key IN ({placeholders})")
