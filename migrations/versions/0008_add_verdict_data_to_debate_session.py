"""debate_session.verdict_data column

Revision ID: 0008
Revises: 0007
Create Date: 2026-05-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("debate_session") as batch:
        batch.add_column(sa.Column("verdict_data", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("debate_session") as batch:
        batch.drop_column("verdict_data")
