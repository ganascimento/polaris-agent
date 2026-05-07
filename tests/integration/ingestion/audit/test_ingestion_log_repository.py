from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from polaris.infra.db.enums import IngestionStatus
from polaris.ingestion.audit.domain import IngestionLog
from polaris.ingestion.audit.repository import IngestionLogRepository


def _make_log(**overrides) -> IngestionLog:
    defaults = dict(
        id=None,
        uploaded_file_ref="/tmp/x.csv",
        uploaded_at=datetime.now(UTC),
        llm_model="gpt-4o-mini",
        raw_llm_response="",
        parsed_count=10,
        flagged_count=0,
        validation_status=IngestionStatus.ok,
    )
    defaults.update(overrides)
    return IngestionLog(**defaults)


def test_insert_assigns_id(integration_db_session: Session):
    repo = IngestionLogRepository(integration_db_session)
    saved = repo.insert(_make_log())
    assert saved.id is not None


def test_find_by_id(integration_db_session: Session):
    repo = IngestionLogRepository(integration_db_session)
    saved = repo.insert(_make_log())
    found = repo.find_by_id(saved.id)
    assert found is not None
    assert found.id == saved.id
    assert repo.find_by_id("missing") is None


def test_list_recent_orders_desc(integration_db_session: Session):
    repo = IngestionLogRepository(integration_db_session)
    base = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    older = repo.insert(_make_log(uploaded_at=base - timedelta(days=1)))
    newer = repo.insert(_make_log(uploaded_at=base))
    rows = repo.list_recent(limit=10)
    assert [r.id for r in rows] == [newer.id, older.id]


def test_list_recent_respects_limit(integration_db_session: Session):
    repo = IngestionLogRepository(integration_db_session)
    for _ in range(5):
        repo.insert(_make_log())
    rows = repo.list_recent(limit=3)
    assert len(rows) == 3
