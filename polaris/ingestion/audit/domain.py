from dataclasses import dataclass
from datetime import datetime

from polaris.infra.db.enums import IngestionStatus


@dataclass
class IngestionLog:
    """Audit row for one ingestion run.

    `validation_status` is computed by the service from `parsed_count` and
    `flagged_count`; the domain accepts whatever the service stored. No
    invariants beyond "non-negative counts" and "non-empty file ref".
    """

    id: str | None
    uploaded_file_ref: str
    uploaded_at: datetime
    llm_model: str
    raw_llm_response: str
    parsed_count: int
    flagged_count: int
    validation_status: IngestionStatus

    def __post_init__(self) -> None:
        if not self.uploaded_file_ref or not self.uploaded_file_ref.strip():
            raise ValueError("uploaded_file_ref is required")
        self.uploaded_file_ref = self.uploaded_file_ref.strip()
        if self.parsed_count < 0:
            raise ValueError(f"parsed_count must be >= 0, got {self.parsed_count}")
        if self.flagged_count < 0:
            raise ValueError(f"flagged_count must be >= 0, got {self.flagged_count}")
