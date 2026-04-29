from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.repository import BankTransactionRepository


def _entity(
    description: str,
    *,
    value: Decimal = Decimal("-100"),
    external_id: str | None = None,
    ingestion_id: str,
    occurred_at: datetime | None = None,
    tx_id: str | None = None,
) -> BankTransaction:
    return BankTransaction(
        id=tx_id,
        occurred_at=occurred_at or datetime(2026, 4, 28, 10, 0, tzinfo=UTC),
        value=value,
        description=description,
        raw_description=description,
        category="other",
        external_id=external_id,
        entry_id=None,
        ingestion_id=ingestion_id,
    )


def test_upsert_dedup_by_external_id(
    integration_db_session: Session, ingestion_id: str
):
    repo = BankTransactionRepository(integration_db_session)
    first = repo.upsert(
        _entity("Cinema", external_id="X1", ingestion_id=ingestion_id)
    )
    second = repo.upsert(
        _entity(
            "Cinema HD",
            external_id="X1",
            ingestion_id=ingestion_id,
            value=Decimal("-110"),
        )
    )
    assert first.id == second.id
    assert second.description == "Cinema HD"
    assert second.value == Decimal("-110")
    count = integration_db_session.scalar(
        select(func.count()).select_from(BankTransactionModel)
    )
    assert count == 1


def test_upsert_without_external_id_inserts(
    integration_db_session: Session, ingestion_id: str
):
    repo = BankTransactionRepository(integration_db_session)
    repo.upsert(_entity("Cinema", ingestion_id=ingestion_id))
    repo.upsert(_entity("Cinema", ingestion_id=ingestion_id))
    # Both inserted (no UNIQUE applies when external_id is null)
    count = integration_db_session.scalar(
        select(func.count()).select_from(BankTransactionModel)
    )
    assert count == 2


def test_save_updates_in_place(
    integration_db_session: Session, ingestion_id: str
):
    repo = BankTransactionRepository(integration_db_session)
    saved = repo.upsert(_entity("Cinema", ingestion_id=ingestion_id))
    saved.description = "Cinema XL"
    repo.save(saved)
    integration_db_session.expire_all()
    persisted = integration_db_session.get(BankTransactionModel, saved.id)
    assert persisted.description == "Cinema XL"


def test_find_by_external_id(
    integration_db_session: Session, ingestion_id: str
):
    repo = BankTransactionRepository(integration_db_session)
    repo.upsert(_entity("Cinema", external_id="X1", ingestion_id=ingestion_id))
    found = repo.find_by_external_id("X1")
    assert found is not None
    assert found.description == "Cinema"
    assert repo.find_by_external_id("missing") is None


def test_find_by_natural_key(
    integration_db_session: Session, ingestion_id: str
):
    repo = BankTransactionRepository(integration_db_session)
    moment = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    repo.upsert(
        _entity(
            "Cinema",
            occurred_at=moment,
            value=Decimal("-100"),
            ingestion_id=ingestion_id,
        )
    )
    found = repo.find_by_natural_key(moment, Decimal("-100"), "CINEMA")
    assert found is not None
    assert repo.find_by_natural_key(moment, Decimal("-200"), "CINEMA") is None


def test_list_for_dedup_window(
    integration_db_session: Session, ingestion_id: str
):
    repo = BankTransactionRepository(integration_db_session)
    base = datetime(2026, 4, 15, 10, 0, tzinfo=UTC)
    inside = repo.upsert(
        _entity("Inside", occurred_at=base, ingestion_id=ingestion_id)
    )
    repo.upsert(
        _entity(
            "Outside",
            occurred_at=base + timedelta(days=10),
            ingestion_id=ingestion_id,
        )
    )
    txs = repo.list_for_dedup_window(
        since=base - timedelta(days=1),
        until=base + timedelta(days=1),
    )
    assert {t.description for t in txs} == {inside.description}
