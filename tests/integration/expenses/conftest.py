"""Helpers for expenses/ integration tests — fabricar parent rows mínimas."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.infra.db.enums import IngestionStatus
from polaris.infra.db.models.ingestion_log import IngestionLogModel


def _new_id() -> str:
    return str(uuid4())


@pytest.fixture()
def ingestion_id(integration_db_session: Session) -> str:
    iid = _new_id()
    integration_db_session.add(
        IngestionLogModel(
            id=iid,
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status=IngestionStatus.ok,
        )
    )
    integration_db_session.flush()
    return iid


__all__ = ["ingestion_id"]
