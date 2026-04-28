"""Invariants on the migration chain.

Catches contributor mistakes when adding new tables:
- New tables MUST ship in their own migration revision (not edited into 0001).
- Migration 0001 MUST keep its frozen snapshot of the original 17 tables.
"""

import importlib.util
import os
import tempfile
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

_FROZEN_INITIAL = frozenset(
    {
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
    }
)


def _load_module(path: Path) -> object:
    spec = importlib.util.spec_from_file_location(f"_mig_{path.stem}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_0001_freeze_matches_original_snapshot():
    """`_INITIAL_TABLES` in 0001 must equal the original 17-table snapshot.

    If you added a new table, ship it in a new migration — do NOT edit 0001.
    """
    mig_0001 = _load_module(Path("migrations/versions/0001_initial_schema.py"))
    frozen = set(mig_0001._INITIAL_TABLES)
    assert frozen == _FROZEN_INITIAL, (
        f"migration 0001 _INITIAL_TABLES drifted from the original snapshot. "
        f"Add new tables in a new migration revision instead. "
        f"Diff: extra={frozen - _FROZEN_INITIAL}, missing={_FROZEN_INITIAL - frozen}"
    )


def test_only_0001_creates_initial_tables():
    """Running just 0001 yields exactly the frozen set — no surprise tables."""
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    url = f"sqlite:///{tmp.name}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    try:
        command.upgrade(cfg, "0001")
        engine = create_engine(url, future=True)
        try:
            tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
            assert tables == _FROZEN_INITIAL
        finally:
            engine.dispose()
    finally:
        os.unlink(tmp.name)
