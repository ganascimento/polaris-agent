from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.enums import IngestionStatus
from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.ingestion.audit.service import IngestionLogService


def test_record_status_ok(integration_db_session: Session):
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=10,
        flagged_count=0,
    )
    assert log.validation_status is IngestionStatus.ok


def test_record_status_partial(integration_db_session: Session):
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=10,
        flagged_count=2,
    )
    assert log.validation_status is IngestionStatus.partial


def test_record_status_failed_when_parsed_zero(integration_db_session: Session):
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=0,
        flagged_count=0,
    )
    assert log.validation_status is IngestionStatus.failed


def test_record_status_failed_when_parsed_zero_even_with_flagged(
    integration_db_session: Session,
):
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=0,
        flagged_count=5,
    )
    assert log.validation_status is IngestionStatus.failed


def test_record_truncates_raw_llm_response(integration_db_session: Session):
    huge = "a" * 10000
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=1,
        flagged_count=0,
        raw_llm_response=huge,
    )
    assert log.raw_llm_response.endswith("... [truncated]")
    assert len(log.raw_llm_response) == 8000 + len("... [truncated]")


def test_record_uses_explicit_llm_model_when_provided(
    integration_db_session: Session,
):
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=1,
        flagged_count=0,
        llm_model="custom-model",
    )
    assert log.llm_model == "custom-model"


def test_record_falls_back_to_unknown_on_config_failure(
    integration_db_session: Session, monkeypatch
):
    """LLMConfigService.load_or_default raises → service falls back to 'unknown'."""

    def boom(self):
        raise RuntimeError("no config")

    monkeypatch.setattr(
        "polaris.llm.service.LLMConfigService.load_or_default", boom
    )
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=1,
        flagged_count=0,
    )
    assert log.llm_model == "unknown"


def test_record_failed_marks_status_failed(integration_db_session: Session):
    log = IngestionLogService(integration_db_session).record_failed(
        uploaded_file_ref="/tmp/x.csv",
        error_message="rejected",
    )
    assert log.validation_status is IngestionStatus.failed
    assert log.parsed_count == 0


def test_does_not_commit(integration_db_session: Session):
    IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=1,
        flagged_count=0,
    )
    integration_db_session.rollback()
    count = integration_db_session.scalar(
        select(func.count()).select_from(IngestionLogModel)
    )
    assert count == 0


def test_caller_commit_persists(integration_db_session: Session):
    IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=1,
        flagged_count=0,
    )
    integration_db_session.commit()
    count = integration_db_session.scalar(
        select(func.count()).select_from(IngestionLogModel)
    )
    assert count == 1


def test_record_uses_provided_uploaded_at(integration_db_session: Session):
    fixed = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    log = IngestionLogService(integration_db_session).record(
        uploaded_file_ref="/tmp/x.csv",
        parsed_count=1,
        flagged_count=0,
        uploaded_at=fixed,
    )
    persisted_at = log.uploaded_at
    if persisted_at.tzinfo is None:
        persisted_at = persisted_at.replace(tzinfo=UTC)
    assert persisted_at == fixed
