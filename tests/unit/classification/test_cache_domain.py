import pytest

from polaris.classification.domain.transaction_category_cache import (
    TransactionCategoryCache,
)
from polaris.infra.db.enums import CategoryCacheSource, TransactionCategory


def _entity(**overrides):
    defaults = {
        "description_normalized": "netflix",
        "category": TransactionCategory.subscriptions,
        "source": CategoryCacheSource.llm,
    }
    defaults.update(overrides)
    return TransactionCategoryCache(**defaults)


def test_cache_post_init_rejects_empty_description():
    with pytest.raises(ValueError, match="description_normalized"):
        _entity(description_normalized="")


def test_cache_post_init_rejects_whitespace_description():
    with pytest.raises(ValueError, match="description_normalized"):
        _entity(description_normalized="   ")


def test_cache_post_init_rejects_negative_hit_count():
    with pytest.raises(ValueError, match="hit_count"):
        _entity(hit_count=-1)


def test_cache_post_init_accepts_zero_hit_count():
    entity = _entity(hit_count=0)
    assert entity.hit_count == 0


def test_cache_holds_transaction_category_enum():
    entity = _entity()
    assert isinstance(entity.category, TransactionCategory)


def test_cache_holds_category_cache_source_enum():
    entity = _entity()
    assert isinstance(entity.source, CategoryCacheSource)


def test_cache_rejects_string_category():
    with pytest.raises(ValueError, match="TransactionCategory"):
        _entity(category="subscriptions")


def test_cache_rejects_string_source():
    with pytest.raises(ValueError, match="CategoryCacheSource"):
        _entity(source="llm")


def test_cache_accepts_none_timestamps():
    entity = _entity()
    assert entity.created_at is None
    assert entity.updated_at is None


def test_cache_domain_module_does_not_import_orm():
    """Inspect the domain module's source — it must not reference SQLAlchemy."""
    from pathlib import Path

    src = Path("polaris/classification/domain/transaction_category_cache.py").read_text()
    assert "sqlalchemy" not in src.lower()
    assert "polaris.infra.db.models" not in src
