from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from polaris.classification import (
    CategoryCacheSource,
    TransactionCategory,
    TransactionCategoryCacheRepository,
)
from polaris.db.models.transaction_category_cache import TransactionCategoryCacheModel


def _seed(
    session: Session,
    description: str,
    category: TransactionCategory,
    source: CategoryCacheSource,
    *,
    hit_count: int = 0,
    updated_at: datetime | None = None,
) -> None:
    row = TransactionCategoryCacheModel(
        description_normalized=description,
        category=category.value,
        source=source,
        hit_count=hit_count,
    )
    if updated_at is not None:
        row.updated_at = updated_at
        row.created_at = updated_at
    session.add(row)
    session.flush()


# ---------------------------------------------------------------------------
# get
# ---------------------------------------------------------------------------


def test_get_returns_none_when_missing(integration_db_session):
    repo = TransactionCategoryCacheRepository(integration_db_session)
    assert repo.get("netflix") is None


def test_get_returns_entity_when_present(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
        hit_count=3,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.get("netflix")
    assert entry is not None
    assert entry.description_normalized == "netflix"
    assert entry.category is TransactionCategory.subscriptions
    assert entry.source is CategoryCacheSource.llm
    assert entry.hit_count == 3


def test_get_does_not_increment_hit_count(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
        hit_count=5,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.get("netflix")
    repo.get("netflix")
    row = integration_db_session.get(TransactionCategoryCacheModel, "netflix")
    assert row.hit_count == 5


def test_get_is_case_sensitive(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    assert repo.get("Netflix") is None


# ---------------------------------------------------------------------------
# increment_hit
# ---------------------------------------------------------------------------


def test_increment_hit_increments_count(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
        hit_count=2,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.increment_hit("netflix")
    row = integration_db_session.get(TransactionCategoryCacheModel, "netflix")
    assert row.hit_count == 3


def test_increment_hit_consecutive(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
        hit_count=0,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.increment_hit("netflix")
    repo.increment_hit("netflix")
    repo.increment_hit("netflix")
    row = integration_db_session.get(TransactionCategoryCacheModel, "netflix")
    assert row.hit_count == 3


def test_increment_hit_noop_when_missing(integration_db_session):
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.increment_hit("nonexistent")  # must not raise


def test_increment_hit_does_not_change_updated_at(integration_db_session):
    earlier = datetime.now(UTC) - timedelta(days=2)
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.user_correction,
        updated_at=earlier,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.increment_hit("netflix")
    row = integration_db_session.get(TransactionCategoryCacheModel, "netflix")
    # updated_at is preserved (not refreshed by the UPDATE)
    persisted = row.updated_at
    if persisted.tzinfo is None:
        persisted = persisted.replace(tzinfo=UTC)
    assert abs((persisted - earlier).total_seconds()) < 2


# ---------------------------------------------------------------------------
# upsert_llm
# ---------------------------------------------------------------------------


def test_upsert_llm_inserts_when_missing(integration_db_session):
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.upsert_llm("netflix", TransactionCategory.subscriptions)
    assert entry.category is TransactionCategory.subscriptions
    assert entry.source is CategoryCacheSource.llm
    assert entry.hit_count == 0


def test_upsert_llm_updates_when_existing_llm(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.other,
        CategoryCacheSource.llm,
        hit_count=4,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.upsert_llm("netflix", TransactionCategory.subscriptions)
    assert entry.category is TransactionCategory.subscriptions
    assert entry.source is CategoryCacheSource.llm
    assert entry.hit_count == 4


def test_upsert_llm_preserves_user_correction(integration_db_session):
    _seed(
        integration_db_session,
        "uber",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
        hit_count=7,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.upsert_llm("uber", TransactionCategory.leisure_and_personal)
    assert entry.category is TransactionCategory.transport
    assert entry.source is CategoryCacheSource.user_correction
    row = integration_db_session.get(TransactionCategoryCacheModel, "uber")
    assert row.hit_count == 7
    assert row.category == "transport"
    assert row.source == CategoryCacheSource.user_correction


# ---------------------------------------------------------------------------
# upsert_user_correction
# ---------------------------------------------------------------------------


def test_upsert_user_correction_inserts_when_missing(integration_db_session):
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.upsert_user_correction("uber", TransactionCategory.transport)
    assert entry.category is TransactionCategory.transport
    assert entry.source is CategoryCacheSource.user_correction


def test_upsert_user_correction_overwrites_llm(integration_db_session):
    _seed(
        integration_db_session,
        "uber",
        TransactionCategory.leisure_and_personal,
        CategoryCacheSource.llm,
        hit_count=2,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.upsert_user_correction("uber", TransactionCategory.transport)
    assert entry.category is TransactionCategory.transport
    assert entry.source is CategoryCacheSource.user_correction
    assert entry.hit_count == 2  # preserved


def test_upsert_user_correction_overwrites_existing_correction(integration_db_session):
    earlier = datetime.now(UTC) - timedelta(days=5)
    _seed(
        integration_db_session,
        "padaria",
        TransactionCategory.food,
        CategoryCacheSource.user_correction,
        updated_at=earlier,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entry = repo.upsert_user_correction("padaria", TransactionCategory.other)
    assert entry.category is TransactionCategory.other
    row = integration_db_session.get(TransactionCategoryCacheModel, "padaria")
    persisted = row.updated_at
    if persisted.tzinfo is None:
        persisted = persisted.replace(tzinfo=UTC)
    assert persisted > earlier


def test_upsert_preserves_hit_count_on_update(integration_db_session):
    _seed(
        integration_db_session,
        "uber",
        TransactionCategory.transport,
        CategoryCacheSource.llm,
        hit_count=10,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.upsert_user_correction("uber", TransactionCategory.transport)
    row = integration_db_session.get(TransactionCategoryCacheModel, "uber")
    assert row.hit_count == 10


# ---------------------------------------------------------------------------
# find_recent_corrections
# ---------------------------------------------------------------------------


def test_find_recent_corrections_ordered_desc(integration_db_session):
    base = datetime.now(UTC) - timedelta(days=10)
    _seed(
        integration_db_session,
        "a",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=1),
    )
    _seed(
        integration_db_session,
        "b",
        TransactionCategory.food,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=3),
    )
    _seed(
        integration_db_session,
        "c",
        TransactionCategory.subscriptions,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=2),
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entries = repo.find_recent_corrections(limit=10)
    descs = [e.description_normalized for e in entries]
    assert descs == ["b", "c", "a"]


def test_find_recent_corrections_excludes_llm(integration_db_session):
    _seed(
        integration_db_session,
        "a",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
    )
    _seed(
        integration_db_session,
        "b",
        TransactionCategory.food,
        CategoryCacheSource.llm,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entries = repo.find_recent_corrections(limit=10)
    assert len(entries) == 1
    assert entries[0].description_normalized == "a"


def test_find_recent_corrections_limit_respected(integration_db_session):
    base = datetime.now(UTC) - timedelta(days=10)
    for i in range(5):
        _seed(
            integration_db_session,
            f"d{i}",
            TransactionCategory.food,
            CategoryCacheSource.user_correction,
            updated_at=base + timedelta(hours=i),
        )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    entries = repo.find_recent_corrections(limit=3)
    assert len(entries) == 3


def test_find_recent_corrections_empty_returns_empty_list(integration_db_session):
    repo = TransactionCategoryCacheRepository(integration_db_session)
    assert repo.find_recent_corrections(limit=10) == []


def test_find_recent_corrections_zero_limit_returns_empty(integration_db_session):
    _seed(
        integration_db_session,
        "a",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
    )
    repo = TransactionCategoryCacheRepository(integration_db_session)
    assert repo.find_recent_corrections(limit=0) == []


def test_repository_does_not_commit(integration_db_session):
    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.upsert_llm("netflix", TransactionCategory.subscriptions)
    integration_db_session.rollback()
    row = integration_db_session.execute(select(TransactionCategoryCacheModel)).scalar_one_or_none()
    assert row is None
