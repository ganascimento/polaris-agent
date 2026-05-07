import os
import tempfile

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

EXPECTED_TABLES = frozenset(
    {
        "alert_config",
        "alert_history",
        "authorized_user",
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
        "locale_config",
        "long_term_commitment",
        "market_rate",
        "transaction_category_cache",
        "user_income_history",
    }
)


def test_all_tables_exist(integration_db_engine):
    insp = inspect(integration_db_engine)
    tables = set(insp.get_table_names()) - {"alembic_version"}
    assert tables == EXPECTED_TABLES


def test_unique_constraints_present(integration_db_engine):
    insp = inspect(integration_db_engine)

    credit_card_uqs = {
        tuple(uq["column_names"]) for uq in insp.get_unique_constraints("credit_card")
    }
    assert ("nickname",) in credit_card_uqs

    credit_card_indexes = {idx["name"] for idx in insp.get_indexes("credit_card")}
    assert "uq_credit_card_last_four" in credit_card_indexes

    invoice_uqs = {
        tuple(uq["column_names"]) for uq in insp.get_unique_constraints("credit_card_invoice")
    }
    assert ("card_id", "reference_month") in invoice_uqs

    line_uqs = {
        tuple(uq["column_names"]) for uq in insp.get_unique_constraints("credit_card_invoice_line")
    }
    assert ("invoice_id", "purchase_id", "installment_number") in line_uqs

    history_uqs = {tuple(uq["column_names"]) for uq in insp.get_unique_constraints("alert_history")}
    assert ("alert_id", "dedup_key") in history_uqs

    fixed_entry_indexes = {idx["name"] for idx in insp.get_indexes("fixed_expense_entry")}
    assert "uq_fixed_expense_entry_template_month" in fixed_entry_indexes

    debate_indexes = {idx["name"] for idx in insp.get_indexes("debate_session")}
    assert "uq_debate_session_paused_user" in debate_indexes

    bank_indexes = {idx["name"] for idx in insp.get_indexes("bank_transaction")}
    assert "uq_bank_transaction_external_id" in bank_indexes


def test_expression_unique_indexes_enforced(integration_db_engine):
    with integration_db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO long_term_commitment "
                "(id, description, category, monthly_value, start_date, remaining_installments) "
                "VALUES ('lt1', 'Faculdade', 'education', 100, '2026-01-01', 12)"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO long_term_commitment "
                    "(id, description, category, monthly_value, start_date, "
                    "remaining_installments) "
                    "VALUES ('lt2', 'faculdade', 'education', 100, '2026-01-01', 12)"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM long_term_commitment"))

        conn.execute(
            text(
                "INSERT INTO fixed_expense_template "
                "(id, description, category, due_day, default_value, kind, active) "
                "VALUES ('tpl1', 'Internet', 'casa', 10, 120, 'recurring', 1)"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO fixed_expense_template "
                    "(id, description, category, due_day, default_value, kind, active) "
                    "VALUES ('tpl2', 'internet', 'casa', 10, 120, 'recurring', 1)"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM fixed_expense_template"))

        conn.execute(
            text(
                "INSERT INTO credit_card (id, nickname, brand, active) "
                "VALUES ('card1', 'Nubank', 'other', 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO credit_card_purchase "
                "(id, card_id, description, purchase_date, total_value, monthly_value, "
                "installments_total, first_installment_month, last_installment_month) "
                "VALUES ('p1', 'card1', 'Notebook', '2026-01-01', 1200, 100, 12, "
                "'2026-01', '2026-12')"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO credit_card_purchase "
                    "(id, card_id, description, purchase_date, total_value, monthly_value, "
                    "installments_total, first_installment_month, last_installment_month) "
                    "VALUES ('p2', 'card1', 'notebook', '2026-01-01', 1200, 100, 12, "
                    "'2026-01', '2026-12')"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM credit_card_purchase"))
        conn.execute(text("DELETE FROM credit_card"))


def test_fixed_expense_entry_partial_unique(integration_db_engine):
    with integration_db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO fixed_expense_template "
                "(id, description, category, due_day, default_value, kind, active) "
                "VALUES ('tpl1', 'Aluguel', 'casa', 5, 2000, 'recurring', 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO fixed_expense_entry "
                "(id, template_id, reference_month, description, category, due_date, value, paid) "
                "VALUES ('e1', 'tpl1', '2026-04', 'Aluguel', 'casa', '2026-04-05', 2000, 0)"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO fixed_expense_entry "
                    "(id, template_id, reference_month, description, category, due_date, "
                    "value, paid) "
                    "VALUES ('e2', 'tpl1', '2026-04', 'Aluguel', 'casa', '2026-04-05', 2000, 0)"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM fixed_expense_entry"))
        conn.execute(text("DELETE FROM fixed_expense_template"))
        conn.execute(
            text(
                "INSERT INTO fixed_expense_entry "
                "(id, template_id, reference_month, description, category, due_date, value, paid) "
                "VALUES ('e3', NULL, '2026-04', 'Pontual', 'casa', '2026-04-05', 50, 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO fixed_expense_entry "
                "(id, template_id, reference_month, description, category, due_date, value, paid) "
                "VALUES ('e4', NULL, '2026-04', 'Pontual', 'casa', '2026-04-05', 50, 0)"
            )
        )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM fixed_expense_entry"))


def test_partial_unique_index_debate_session_paused(integration_db_engine):
    with integration_db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO debate_session (id, telegram_user_id, snapshot_data, status) "
                "VALUES ('a', 1, '{}', 'paused_awaiting_user')"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO debate_session (id, telegram_user_id, snapshot_data, status) "
                    "VALUES ('b', 1, '{}', 'paused_awaiting_user')"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM debate_session"))
        conn.execute(
            text(
                "INSERT INTO debate_session (id, telegram_user_id, snapshot_data, status) "
                "VALUES ('c', 2, '{}', 'running')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO debate_session (id, telegram_user_id, snapshot_data, status) "
                "VALUES ('d', 2, '{}', 'running')"
            )
        )
        conn.execute(text("DELETE FROM debate_session"))


def test_partial_unique_external_id(integration_db_engine):
    ingestion_cols = "id, uploaded_file_ref, llm_model, raw_llm_response, validation_status"
    bt_cols_no_ext = "id, occurred_at, value, description, raw_description, category, ingestion_id"
    bt_cols_with_ext = (
        "id, occurred_at, value, description, raw_description, category, external_id, ingestion_id"
    )
    with integration_db_engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO ingestion_log ({ingestion_cols}) VALUES ('ing1', 'x', 'm', '', 'ok')"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO bank_transaction ({bt_cols_no_ext}) "
                "VALUES ('t1', '2026-01-01 00:00:00', -10, 'd', 'd', 'cat', 'ing1')"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO bank_transaction ({bt_cols_no_ext}) "
                "VALUES ('t2', '2026-01-02 00:00:00', -10, 'd', 'd', 'cat', 'ing1')"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO bank_transaction ({bt_cols_with_ext}) "
                "VALUES ('t3', '2026-01-03 00:00:00', -10, 'd', 'd', 'cat', 'ext1', 'ing1')"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    f"INSERT INTO bank_transaction ({bt_cols_with_ext}) "
                    "VALUES ('t4', '2026-01-04 00:00:00', -10, 'd', 'd', 'cat', 'ext1', 'ing1')"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM bank_transaction"))
        conn.execute(text("DELETE FROM ingestion_log"))


def test_llm_config_singleton_check(integration_db_engine):
    with integration_db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO llm_config (id, provider, model, api_key) "
                "VALUES (1, 'anthropic', 'claude-sonnet-4-6', 'k')"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO llm_config (id, provider, model, api_key) "
                    "VALUES (2, 'openai', 'gpt-4o-mini', 'k')"
                )
            )

    with integration_db_engine.begin() as conn:
        conn.execute(text("DELETE FROM llm_config"))


def test_downgrade_removes_all():
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    url = f"sqlite:///{tmp.name}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    try:
        command.upgrade(cfg, "head")
        engine = create_engine(url, future=True)
        try:
            assert set(inspect(engine).get_table_names()) - {"alembic_version"} == EXPECTED_TABLES
        finally:
            engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_engine(url, future=True)
        try:
            assert set(inspect(engine).get_table_names()) - {"alembic_version"} == set()
        finally:
            engine.dispose()
    finally:
        os.unlink(tmp.name)
