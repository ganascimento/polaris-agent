from dataclasses import dataclass
from datetime import datetime

from polaris.infra.db.enums import LLMProvider


@dataclass
class LLMConfig:
    id: int
    provider: LLMProvider
    model: str
    api_key: str
    updated_at: datetime

    def __post_init__(self) -> None:
        if self.id != 1:
            raise ValueError("LLMConfig.id must be 1 (singleton)")
        if not self.model:
            raise ValueError("LLMConfig.model must not be empty")
        if not self.api_key:
            raise ValueError("LLMConfig.api_key must not be empty")
