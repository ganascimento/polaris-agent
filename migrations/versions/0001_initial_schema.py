"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-04-27

"""

from alembic import op

from polaris.db import models  # noqa: F401  (register all models on Base.metadata)
from polaris.db.base import Base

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


def _initial_tables() -> list:
    return [Base.metadata.tables[name] for name in _INITIAL_TABLES]


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), tables=_initial_tables())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind(), tables=_initial_tables())
