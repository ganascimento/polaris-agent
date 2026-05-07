"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-04-27

"""

from alembic import op
from sqlalchemy import MetaData

from polaris.infra.db import models  # noqa: F401  (register all models on Base.metadata)
from polaris.infra.db.base import Base

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None

# Snapshot of tables that existed at feature 03. New tables ship in their own migration
# (e.g. authorized_user in 0002) — exclude them here to keep this revision stable.
_INITIAL_TABLES: tuple[str, ...] = (
    "alert_config",
    "alert_history",
    "bank_transaction",
    "conversation_session",
    "credit_card",
    "credit_card_invoice",
    "credit_card_invoice_line",
    "credit_card_purchase",
    "debate_session",
    "fixed_expense_entry",
    "fixed_expense_template",
    "ingestion_log",
    "llm_config",
    "llm_usage",
    "long_term_commitment",
    "market_rate",
    "transaction_category_cache",
)

# Columns added by later migrations — exclude from the initial snapshot so the
# corresponding migration is the one that adds them. Maps `table_name` to the
# set of column names introduced after 0001.
_COLUMNS_ADDED_LATER: dict[str, frozenset[str]] = {
    "credit_card_purchase": frozenset({"category"}),  # added in 0003
    "debate_session": frozenset({"r3_messages", "verdict_data"}),  # added in 0007 / 0008
}


def _initial_metadata() -> MetaData:
    """Build a metadata snapshot pinned to the feature-03 schema.

    Tables defined later (e.g. `authorized_user`) are excluded; columns added
    by later migrations are stripped from their tables before `create_all`.
    """
    snapshot = MetaData()
    for name in _INITIAL_TABLES:
        original = Base.metadata.tables[name]
        excluded = _COLUMNS_ADDED_LATER.get(name, frozenset())
        copied = original.to_metadata(snapshot)
        for col_name in excluded:
            if col_name in copied.c:
                copied._columns.remove(copied.c[col_name])
    return snapshot


def upgrade() -> None:
    _initial_metadata().create_all(bind=op.get_bind())


def downgrade() -> None:
    _initial_metadata().drop_all(bind=op.get_bind())
