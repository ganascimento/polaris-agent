from datetime import UTC, datetime

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from polaris.classification.domain.transaction_category_cache import (
    TransactionCategoryCache,
)
from polaris.classification.mapper import TransactionCategoryCacheMapper
from polaris.infra.db.enums import CategoryCacheSource, TransactionCategory
from polaris.infra.db.models.transaction_category_cache import TransactionCategoryCacheModel


class TransactionCategoryCacheRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, description_normalized: str) -> TransactionCategoryCache | None:
        row = self._session.get(TransactionCategoryCacheModel, description_normalized)
        return TransactionCategoryCacheMapper.to_entity(row) if row else None

    def find_recent_corrections(self, *, limit: int) -> list[TransactionCategoryCache]:
        if limit <= 0:
            return []
        rows = (
            self._session.execute(
                select(TransactionCategoryCacheModel)
                .where(TransactionCategoryCacheModel.source == CategoryCacheSource.user_correction)
                .order_by(TransactionCategoryCacheModel.updated_at.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [TransactionCategoryCacheMapper.to_entity(r) for r in rows]

    def increment_hit(self, description_normalized: str) -> None:
        self._session.execute(
            update(TransactionCategoryCacheModel)
            .where(TransactionCategoryCacheModel.description_normalized == description_normalized)
            .values(
                hit_count=TransactionCategoryCacheModel.hit_count + 1,
                updated_at=TransactionCategoryCacheModel.updated_at,
            )
        )
        self._session.flush()

    def upsert_llm(
        self,
        description_normalized: str,
        category: TransactionCategory,
    ) -> TransactionCategoryCache:
        existing = self._session.get(TransactionCategoryCacheModel, description_normalized)
        if existing is not None:
            if existing.source == CategoryCacheSource.user_correction:
                logger.debug(
                    "cache: refusing llm overwrite of user_correction for {}",
                    description_normalized,
                )
                return TransactionCategoryCacheMapper.to_entity(existing)
            existing.category = category.value
            self._session.flush()
            return TransactionCategoryCacheMapper.to_entity(existing)
        entity = TransactionCategoryCache(
            description_normalized=description_normalized,
            category=category,
            source=CategoryCacheSource.llm,
        )
        row = TransactionCategoryCacheMapper.to_model(entity)
        self._session.add(row)
        self._session.flush()
        return TransactionCategoryCacheMapper.to_entity(row)

    def upsert_user_correction(
        self,
        description_normalized: str,
        category: TransactionCategory,
        *,
        now: datetime | None = None,
    ) -> TransactionCategoryCache:
        effective_now = now or datetime.now(UTC)
        existing = self._session.get(TransactionCategoryCacheModel, description_normalized)
        if existing is not None:
            existing.category = category.value
            existing.source = CategoryCacheSource.user_correction
            existing.updated_at = effective_now
            self._session.flush()
            return TransactionCategoryCacheMapper.to_entity(existing)
        entity = TransactionCategoryCache(
            description_normalized=description_normalized,
            category=category,
            source=CategoryCacheSource.user_correction,
        )
        row = TransactionCategoryCacheMapper.to_model(entity)
        row.updated_at = effective_now
        self._session.add(row)
        self._session.flush()
        return TransactionCategoryCacheMapper.to_entity(row)
