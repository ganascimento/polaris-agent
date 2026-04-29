"""Application service for `ingestion_log` writes.

Computes `validation_status` from counts, truncates `raw_llm_response`, and
falls back to the configured LLM model when the caller doesn't provide one.
The service does not commit — entrypoints own the transaction.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from loguru import logger
from sqlalchemy.orm import Session

from polaris.db.enums import IngestionStatus
from polaris.ingestion.audit.domain import IngestionLog
from polaris.ingestion.audit.repository import IngestionLogRepository

_RAW_RESPONSE_LIMIT = 8000
_TRUNCATION_SUFFIX = "... [truncated]"


def _truncate_raw_response(response: str | None) -> str:
    if not response:
        return ""
    if len(response) <= _RAW_RESPONSE_LIMIT:
        return response
    return response[:_RAW_RESPONSE_LIMIT] + _TRUNCATION_SUFFIX


def _resolve_status(parsed_count: int, flagged_count: int) -> IngestionStatus:
    if parsed_count == 0:
        return IngestionStatus.failed
    if flagged_count > 0:
        return IngestionStatus.partial
    return IngestionStatus.ok


class IngestionLogService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = IngestionLogRepository(session)

    def record(
        self,
        *,
        uploaded_file_ref: str,
        parsed_count: int,
        flagged_count: int,
        llm_model: str | None = None,
        raw_llm_response: str | None = None,
        uploaded_at: datetime | None = None,
    ) -> IngestionLog:
        effective_model = llm_model or self._resolve_llm_model()
        log = IngestionLog(
            id=str(uuid4()),
            uploaded_file_ref=uploaded_file_ref,
            uploaded_at=uploaded_at or datetime.now(UTC),
            llm_model=effective_model,
            raw_llm_response=_truncate_raw_response(raw_llm_response),
            parsed_count=parsed_count,
            flagged_count=flagged_count,
            validation_status=_resolve_status(parsed_count, flagged_count),
        )
        return self._repo.insert(log)

    def record_failed(
        self,
        *,
        uploaded_file_ref: str,
        llm_model: str | None = None,
        raw_llm_response: str | None = None,
        error_message: str | None = None,
        uploaded_at: datetime | None = None,
    ) -> IngestionLog:
        if error_message:
            logger.error("ingestion_log: {} ({})", error_message, uploaded_file_ref)
        effective_model = llm_model or self._resolve_llm_model()
        log = IngestionLog(
            id=str(uuid4()),
            uploaded_file_ref=uploaded_file_ref,
            uploaded_at=uploaded_at or datetime.now(UTC),
            llm_model=effective_model,
            raw_llm_response=_truncate_raw_response(raw_llm_response),
            parsed_count=0,
            flagged_count=0,
            validation_status=IngestionStatus.failed,
        )
        return self._repo.insert(log)

    def _resolve_llm_model(self) -> str:
        try:
            from polaris.llm.service import LLMConfigService

            config = LLMConfigService(self._session).load_or_default()
            return config.model
        except Exception:
            logger.debug(
                "ingestion_log: LLMConfigService unavailable; falling back to 'unknown'"
            )
            return "unknown"
