from datetime import UTC, datetime

import pytest

from polaris.infra.db.enums import IngestionStatus
from polaris.ingestion.audit.domain import IngestionLog


def _make(**overrides) -> IngestionLog:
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


def test_validations():
    with pytest.raises(ValueError, match="uploaded_file_ref"):
        _make(uploaded_file_ref="   ")
    with pytest.raises(ValueError, match="parsed_count"):
        _make(parsed_count=-1)
    with pytest.raises(ValueError, match="flagged_count"):
        _make(flagged_count=-1)


def test_strips_uploaded_file_ref():
    log = _make(uploaded_file_ref="  /tmp/x.csv  ")
    assert log.uploaded_file_ref == "/tmp/x.csv"


def test_validation_status_enum_values():
    assert IngestionStatus.ok.value == "ok"
    assert IngestionStatus.partial.value == "partial"
    assert IngestionStatus.failed.value == "failed"


def test_domain_does_not_correct_inconsistent_status():
    """Per spec: domain stores whatever the service computed; no auto-fix."""
    log = _make(parsed_count=0, validation_status=IngestionStatus.ok)
    assert log.validation_status is IngestionStatus.ok
