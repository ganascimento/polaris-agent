from polaris.classification.domain.transaction_category_cache import (
    TransactionCategoryCache,
)
from polaris.infra.db.enums import CategoryCacheSource, TransactionCategory
from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.transaction_category_cache import TransactionCategoryCacheModel


class TransactionCategoryCacheMapper(
    Mapper[TransactionCategoryCacheModel, TransactionCategoryCache]
):
    model = TransactionCategoryCacheModel
    entity = TransactionCategoryCache

    @classmethod
    def to_entity(cls, row: TransactionCategoryCacheModel) -> TransactionCategoryCache:
        source = (
            row.source
            if isinstance(row.source, CategoryCacheSource)
            else CategoryCacheSource(row.source)
        )
        return TransactionCategoryCache(
            description_normalized=row.description_normalized,
            category=TransactionCategory(row.category),
            source=source,
            hit_count=row.hit_count,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @classmethod
    def to_model(
        cls,
        entity: TransactionCategoryCache,
        row: TransactionCategoryCacheModel | None = None,
    ) -> TransactionCategoryCacheModel:
        if row is None:
            return TransactionCategoryCacheModel(
                description_normalized=entity.description_normalized,
                category=entity.category.value,
                source=entity.source,
                hit_count=entity.hit_count,
            )
        row.category = entity.category.value
        row.source = entity.source
        row.hit_count = entity.hit_count
        return row
