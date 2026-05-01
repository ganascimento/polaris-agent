from datetime import date, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from polaris.db.models import (
    AlertConfigModel,
    BankTransactionModel,
    CreditCardInvoiceModel,
    CreditCardModel,
    IngestionLogModel,
    TransactionCategoryCacheModel,
)
from polaris.db.upsert import upsert, upsert_returning


def _new_id() -> str:
    return str(uuid4())


def _count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


@pytest.fixture(autouse=True)
def _wipe_alert_config(integration_db_session):
    """Migration 0005 pre-populates `alert_config` with 12 default rows; this
    file uses that table as a generic playground for the upsert helper, so we
    wipe before each test. The session-level transaction rollback restores
    the rows after the test."""
    integration_db_session.execute(text("DELETE FROM alert_config"))
    integration_db_session.flush()


def test_upsert_inserts_new_row(integration_db_session):
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "low_balance", "enabled": True, "thresholds": {"min": 500}},
    )
    assert _count(integration_db_session, AlertConfigModel) == 1


def test_upsert_updates_on_conflict(integration_db_session):
    base_values = {"alert_id": "x1", "enabled": True, "thresholds": {"min": 500}}
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values=base_values,
    )
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={**base_values, "enabled": False},
    )
    assert _count(integration_db_session, AlertConfigModel) == 1
    row = integration_db_session.execute(
        select(AlertConfigModel).where(AlertConfigModel.alert_id == "x1")
    ).scalar_one()
    assert row.enabled is False


def test_upsert_with_explicit_update_columns(integration_db_session):
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "x2", "enabled": True, "thresholds": {"min": 500}},
    )
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "x2", "enabled": False, "thresholds": {"min": 999}},
        update_columns=["enabled"],
    )
    row = integration_db_session.execute(
        select(AlertConfigModel).where(AlertConfigModel.alert_id == "x2")
    ).scalar_one()
    assert row.enabled is False
    assert row.thresholds == {"min": 500}


def test_upsert_default_update_columns_excludes_conflict_columns(integration_db_session):
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "x3", "enabled": True, "thresholds": {"min": 1}},
    )
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "x3", "enabled": False, "thresholds": {"min": 2}},
    )
    row = integration_db_session.execute(
        select(AlertConfigModel).where(AlertConfigModel.alert_id == "x3")
    ).scalar_one()
    assert row.enabled is False
    assert row.thresholds == {"min": 2}


def test_upsert_batch_inserts_multiple_rows(integration_db_session):
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values=[
            {"alert_id": "b1", "enabled": True, "thresholds": None},
            {"alert_id": "b2", "enabled": True, "thresholds": None},
            {"alert_id": "b3", "enabled": False, "thresholds": None},
        ],
    )
    assert _count(integration_db_session, AlertConfigModel) == 3


def test_upsert_composite_unique_key(integration_db_session):
    card_id = _new_id()
    ingestion_id = _new_id()
    integration_db_session.add(
        CreditCardModel(id=card_id, nickname="Nubank", brand="other", active=True)
    )
    integration_db_session.add(
        IngestionLogModel(
            id=ingestion_id,
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status="ok",
        )
    )
    integration_db_session.flush()

    invoice_id_1 = _new_id()
    upsert(
        integration_db_session,
        CreditCardInvoiceModel,
        conflict_columns=["card_id", "reference_month"],
        values={
            "id": invoice_id_1,
            "card_id": card_id,
            "reference_month": "2026-04",
            "closing_date": date(2026, 4, 28),
            "due_date": date(2026, 5, 5),
            "total_value": 1000,
            "status": "draft",
            "ingestion_id": ingestion_id,
        },
    )
    upsert(
        integration_db_session,
        CreditCardInvoiceModel,
        conflict_columns=["card_id", "reference_month"],
        values={
            "id": _new_id(),
            "card_id": card_id,
            "reference_month": "2026-04",
            "closing_date": date(2026, 4, 28),
            "due_date": date(2026, 5, 5),
            "total_value": 2000,
            "status": "closed",
            "ingestion_id": ingestion_id,
        },
    )
    rows = integration_db_session.execute(select(CreditCardInvoiceModel)).scalars().all()
    assert len(rows) == 1
    assert rows[0].total_value == 2000


def test_upsert_partial_unique_external_id(integration_db_session):
    ingestion_id = _new_id()
    integration_db_session.add(
        IngestionLogModel(
            id=ingestion_id,
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status="ok",
        )
    )
    integration_db_session.flush()

    where = text("external_id IS NOT NULL")

    for ext_id in [None, None]:
        upsert(
            integration_db_session,
            BankTransactionModel,
            conflict_columns=["external_id"],
            values={
                "id": _new_id(),
                "occurred_at": datetime(2026, 1, 1, 0, 0, 0),
                "value": -10,
                "description": "d",
                "raw_description": "d",
                "category": "cat",
                "external_id": ext_id,
                "ingestion_id": ingestion_id,
            },
            conflict_where=where,
        )

    upsert(
        integration_db_session,
        BankTransactionModel,
        conflict_columns=["external_id"],
        values={
            "id": _new_id(),
            "occurred_at": datetime(2026, 1, 1, 0, 0, 0),
            "value": -10,
            "description": "d",
            "raw_description": "d",
            "category": "cat",
            "external_id": "EXT1",
            "ingestion_id": ingestion_id,
        },
        conflict_where=where,
    )
    upsert(
        integration_db_session,
        BankTransactionModel,
        conflict_columns=["external_id"],
        values={
            "id": _new_id(),
            "occurred_at": datetime(2026, 1, 1, 0, 0, 0),
            "value": -20,
            "description": "d2",
            "raw_description": "d2",
            "category": "cat",
            "external_id": "EXT1",
            "ingestion_id": ingestion_id,
        },
        conflict_where=where,
    )

    null_count = integration_db_session.scalar(
        select(func.count())
        .select_from(BankTransactionModel)
        .where(BankTransactionModel.external_id.is_(None))
    )
    ext1_rows = (
        integration_db_session.execute(
            select(BankTransactionModel).where(BankTransactionModel.external_id == "EXT1")
        )
        .scalars()
        .all()
    )
    assert null_count == 2
    assert len(ext1_rows) == 1
    assert ext1_rows[0].value == -20


def test_upsert_user_correction_overrides_llm(integration_db_session):
    upsert(
        integration_db_session,
        TransactionCategoryCacheModel,
        conflict_columns=["description_normalized"],
        values={
            "description_normalized": "uber",
            "category": "transporte",
            "source": "llm",
        },
    )
    upsert(
        integration_db_session,
        TransactionCategoryCacheModel,
        conflict_columns=["description_normalized"],
        values={
            "description_normalized": "uber",
            "category": "lazer",
            "source": "user_correction",
        },
        update_columns=["category", "source"],
    )
    row = integration_db_session.execute(
        select(TransactionCategoryCacheModel).where(
            TransactionCategoryCacheModel.description_normalized == "uber"
        )
    ).scalar_one()
    assert row.source == "user_correction"
    assert row.category == "lazer"


def test_upsert_returning_returns_record(integration_db_session):
    row = upsert_returning(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "ret1", "enabled": True, "thresholds": {"k": 1}},
    )
    assert row.alert_id == "ret1"
    assert row.enabled is True


def test_upsert_empty_values_dict_raises(integration_db_session):
    with pytest.raises(ValueError):
        upsert(
            integration_db_session,
            AlertConfigModel,
            conflict_columns=["alert_id"],
            values={},
        )


def test_upsert_empty_values_list_raises(integration_db_session):
    with pytest.raises(ValueError):
        upsert(
            integration_db_session,
            AlertConfigModel,
            conflict_columns=["alert_id"],
            values=[],
        )


def test_upsert_empty_conflict_columns_raises(integration_db_session):
    with pytest.raises(ValueError):
        upsert(
            integration_db_session,
            AlertConfigModel,
            conflict_columns=[],
            values={"alert_id": "x", "enabled": True},
        )


def test_upsert_unknown_conflict_column_raises(integration_db_session):
    with pytest.raises(KeyError):
        upsert(
            integration_db_session,
            AlertConfigModel,
            conflict_columns=["does_not_exist"],
            values={"alert_id": "x", "enabled": True},
        )


def test_upsert_unknown_update_column_raises(integration_db_session):
    with pytest.raises(KeyError):
        upsert(
            integration_db_session,
            AlertConfigModel,
            conflict_columns=["alert_id"],
            values={"alert_id": "x", "enabled": True},
            update_columns=["nope"],
        )


def test_upsert_returning_with_conflict_where(integration_db_session):
    ingestion_id = _new_id()
    integration_db_session.add(
        IngestionLogModel(
            id=ingestion_id,
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status="ok",
        )
    )
    integration_db_session.flush()
    where = text("external_id IS NOT NULL")

    row = upsert_returning(
        integration_db_session,
        BankTransactionModel,
        conflict_columns=["external_id"],
        values={
            "id": _new_id(),
            "occurred_at": datetime(2026, 2, 1, 0, 0, 0),
            "value": -42,
            "description": "ret",
            "raw_description": "ret",
            "category": "cat",
            "external_id": "EXT_RET",
            "ingestion_id": ingestion_id,
        },
        conflict_where=where,
    )
    assert row.external_id == "EXT_RET"
    assert row.value == -42


def test_upsert_batch_with_heterogeneous_keys_raises(integration_db_session):
    with pytest.raises(ValueError):
        upsert(
            integration_db_session,
            AlertConfigModel,
            conflict_columns=["alert_id"],
            values=[
                {"alert_id": "h1", "enabled": True, "thresholds": {"a": 1}},
                {"alert_id": "h2", "enabled": False},
            ],
        )


def test_upsert_does_not_commit(integration_db_session):
    upsert(
        integration_db_session,
        AlertConfigModel,
        conflict_columns=["alert_id"],
        values={"alert_id": "rb1", "enabled": True, "thresholds": None},
    )
    assert integration_db_session.in_transaction()


# ---- upsert_returning_model ----


def test_upsert_returning_model_returns_model_instance(integration_db_session):
    from polaris.db.upsert import upsert_returning_model

    row = upsert_returning_model(
        integration_db_session,
        CreditCardModel,
        conflict_columns=["nickname"],
        values={"id": "c1", "nickname": "Nubank", "brand": "other", "active": True},
    )
    assert isinstance(row, CreditCardModel)
    assert row.id == "c1"
    assert row.nickname == "Nubank"


def test_upsert_returning_model_updates_in_place(integration_db_session):
    from polaris.db.upsert import upsert_returning_model

    upsert_returning_model(
        integration_db_session,
        CreditCardModel,
        conflict_columns=["nickname"],
        values={"id": "c1", "nickname": "Nubank", "brand": "other", "active": True},
    )
    row = upsert_returning_model(
        integration_db_session,
        CreditCardModel,
        conflict_columns=["nickname"],
        values={"id": "c1", "nickname": "Nubank", "brand": "visa", "active": False},
        update_columns=["brand", "active"],
    )
    assert row.brand == "visa"
    assert row.active is False
    assert _count(integration_db_session, CreditCardModel) == 1
