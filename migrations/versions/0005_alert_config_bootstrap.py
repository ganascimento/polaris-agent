"""alert_config defaults bootstrap

Revision ID: 0005
Revises: 0004
Create Date: 2026-04-30
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None


_DEFAULTS: list[tuple[str, dict | None]] = [
    ("low_balance", {"min_balance": 0}),
    ("overdue_unpaid", None),
    ("invoice_above_average", {"pct_above_avg_3m": 20}),
    ("category_over_average", {"pct_of_avg_3m": 100}),
    ("idle_personal_spending", {"weeks": 3}),
    ("new_subscription", None),
    ("subscription_overlimit", {"max_per_subcategory": 3}),
    ("installment_freed_next", None),
    ("surplus_streak", {"months": 3}),
    ("commitment_ending", {"months_ahead": 3}),
    ("bills_due_today", None),
    ("invoice_closed", None),
]


def upgrade() -> None:
    table = sa.table(
        "alert_config",
        sa.column("alert_id", sa.String),
        sa.column("enabled", sa.Boolean),
        sa.column("thresholds", sa.JSON),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(UTC)
    op.bulk_insert(
        table,
        [
            {
                "alert_id": alert_id,
                "enabled": True,
                "thresholds": thresholds,
                "updated_at": now,
            }
            for alert_id, thresholds in _DEFAULTS
        ],
    )


def downgrade() -> None:
    placeholders = ", ".join(f"'{aid}'" for aid, _ in _DEFAULTS)
    op.execute(f"DELETE FROM alert_config WHERE alert_id IN ({placeholders})")
