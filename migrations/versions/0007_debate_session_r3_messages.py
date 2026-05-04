"""debate_session.r3_messages column

Revision ID: 0007
Revises: 0006
Create Date: 2026-05-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("debate_session") as batch:
        batch.add_column(sa.Column("r3_messages", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("debate_session") as batch:
        batch.drop_column("r3_messages")
