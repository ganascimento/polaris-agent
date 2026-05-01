"""locale_config singleton table

Revision ID: 0004
Revises: 0003
Create Date: 2026-04-29
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "locale_config",
        sa.Column("id", sa.Integer(), primary_key=True, server_default="1"),
        sa.Column("locale", sa.String(length=10), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
        sa.CheckConstraint("id = 1", name="ck_locale_config_singleton"),
    )


def downgrade() -> None:
    op.drop_table("locale_config")
