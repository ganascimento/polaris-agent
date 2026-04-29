from unittest.mock import MagicMock

import pytest

from polaris.classification import (
    FEW_SHOT_K_DEFAULT,
    CategoryCacheSource,
    FewShotExample,
    TransactionCategory,
    TransactionCategoryCache,
    TransactionCategoryCacheRepository,
    build_few_shot,
)


def _entry(description: str, category: TransactionCategory) -> TransactionCategoryCache:
    return TransactionCategoryCache(
        description_normalized=description,
        category=category,
        source=CategoryCacheSource.user_correction,
    )


def test_few_shot_k_default_is_ten():
    assert FEW_SHOT_K_DEFAULT == 10


def test_build_few_shot_with_k_zero_returns_empty():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    result = build_few_shot(repo, k=0)
    assert result == []
    repo.find_recent_corrections.assert_not_called()


def test_build_few_shot_negative_k_raises():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    with pytest.raises(ValueError, match="k must be >= 0"):
        build_few_shot(repo, k=-1)
    repo.find_recent_corrections.assert_not_called()


def test_build_few_shot_maps_entries_to_examples():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    repo.find_recent_corrections.return_value = [
        _entry("uber", TransactionCategory.transport),
        _entry("netflix", TransactionCategory.subscriptions),
        _entry("padaria", TransactionCategory.food),
    ]
    result = build_few_shot(repo, k=10)
    assert len(result) == 3
    assert all(isinstance(ex, FewShotExample) for ex in result)
    assert result[0].description == "uber"
    assert result[0].category is TransactionCategory.transport
    assert result[1].description == "netflix"
    assert result[2].description == "padaria"


def test_build_few_shot_preserves_order():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    repo.find_recent_corrections.return_value = [
        _entry("b", TransactionCategory.food),
        _entry("a", TransactionCategory.transport),
        _entry("c", TransactionCategory.subscriptions),
    ]
    result = build_few_shot(repo, k=5)
    assert [ex.description for ex in result] == ["b", "a", "c"]


def test_build_few_shot_passes_k_to_repo():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    repo.find_recent_corrections.return_value = []
    build_few_shot(repo, k=7)
    repo.find_recent_corrections.assert_called_once_with(limit=7)


def test_build_few_shot_empty_repo_returns_empty():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    repo.find_recent_corrections.return_value = []
    assert build_few_shot(repo, k=10) == []


def test_build_few_shot_default_k_uses_constant():
    repo = MagicMock(spec=TransactionCategoryCacheRepository)
    repo.find_recent_corrections.return_value = []
    build_few_shot(repo)
    repo.find_recent_corrections.assert_called_once_with(limit=FEW_SHOT_K_DEFAULT)
