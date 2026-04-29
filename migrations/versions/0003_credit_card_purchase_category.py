"""credit_card_purchase.category column

Revision ID: 0003
Revises: 0002
Create Date: 2026-04-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("credit_card_purchase") as batch:
        batch.add_column(
            sa.Column(
                "category",
                sa.String(),
                nullable=False,
                server_default="other",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("credit_card_purchase") as batch:
        batch.drop_column("category")
