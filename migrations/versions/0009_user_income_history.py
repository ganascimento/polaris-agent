"""user_income_history table

Revision ID: 0009
Revises: 0008
Create Date: 2026-05-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_income_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("monthly_income", sa.Numeric(14, 2), nullable=False),
        sa.Column(
            "income_source",
            sa.String(),
            nullable=False,
            server_default="user_declared",
        ),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_user_income_history"),
    )
    op.create_index(
        "ix_user_income_history_user_effective",
        "user_income_history",
        ["telegram_user_id", "effective_date", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_user_income_history_user_effective", table_name="user_income_history")
    op.drop_table("user_income_history")
