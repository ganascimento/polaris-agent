from dataclasses import dataclass
from datetime import datetime

from polaris.infra.db.enums import CategoryCacheSource, TransactionCategory


@dataclass
class TransactionCategoryCache:
    description_normalized: str
    category: TransactionCategory
    source: CategoryCacheSource
    hit_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.description_normalized or not self.description_normalized.strip():
            raise ValueError("description_normalized must be non-empty")
        if self.hit_count < 0:
            raise ValueError(f"hit_count must be >= 0, got {self.hit_count}")
        if not isinstance(self.category, TransactionCategory):
            raise ValueError(
                f"category must be TransactionCategory, got {type(self.category).__name__}"
            )
        if not isinstance(self.source, CategoryCacheSource):
            raise ValueError(
                f"source must be CategoryCacheSource, got {type(self.source).__name__}"
            )
