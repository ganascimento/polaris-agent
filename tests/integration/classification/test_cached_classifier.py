from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select

from polaris.classification import (
    CachedTransactionClassifier,
    CategoryCacheSource,
    ClassificationResult,
    FewShotExample,
    TransactionCategory,
    TransactionCategoryCacheRepository,
    TransactionClassifier,
)
from polaris.db.models.transaction_category_cache import TransactionCategoryCacheModel
from polaris.llm import BudgetExceededError


def _seed(session, description, category, source, *, hit_count=0, updated_at=None):
    row = TransactionCategoryCacheModel(
        description_normalized=description,
        category=category.value,
        source=source,
        hit_count=hit_count,
    )
    if updated_at is not None:
        row.updated_at = updated_at
        row.created_at = updated_at
    session.add(row)
    session.flush()


def _stub_inner(result: ClassificationResult) -> MagicMock:
    inner = MagicMock(spec=TransactionClassifier)
    inner.classify.return_value = result
    return inner


# ---------------------------------------------------------------------------
# Cache hit cases
# ---------------------------------------------------------------------------


def test_cached_classify_hit_llm_skips_inner(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
    )
    inner = MagicMock(spec=TransactionClassifier)
    inner.classify.side_effect = AssertionError("inner must not be called on cache hit")
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    result = wrapper.classify("Netflix")
    assert result.category is TransactionCategory.subscriptions
    assert result.confidence == "high"
    assert result.description_normalized == "netflix"
    assert result.source == "cache_llm"
    inner.classify.assert_not_called()


def test_cached_classify_hit_user_correction_skips_inner(integration_db_session):
    _seed(
        integration_db_session,
        "uber",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
    )
    inner = MagicMock(spec=TransactionClassifier)
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    result = wrapper.classify("Uber")
    assert result.source == "cache_user_correction"
    assert result.category is TransactionCategory.transport
    inner.classify.assert_not_called()


def test_cached_classify_hit_increments_hit_count(integration_db_session):
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.llm,
        hit_count=5,
    )
    inner = MagicMock(spec=TransactionClassifier)
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    wrapper.classify("Netflix")
    row = integration_db_session.get(TransactionCategoryCacheModel, "netflix")
    assert row.hit_count == 6


# ---------------------------------------------------------------------------
# Miss + LLM
# ---------------------------------------------------------------------------


def test_cached_classify_miss_calls_inner_and_persists(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="uber eats",
            source="llm",
        )
    )
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    result = wrapper.classify("Uber Eats")
    assert result.category is TransactionCategory.food
    assert result.source == "llm"
    row = integration_db_session.get(TransactionCategoryCacheModel, "uber eats")
    assert row is not None
    assert row.category == "food"
    assert row.source == CategoryCacheSource.llm


def test_cached_classify_miss_with_fallback_does_not_persist(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.other,
            confidence="low",
            description_normalized="x",
            source="fallback",
        )
    )
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    wrapper.classify("X")
    count = integration_db_session.scalar(
        select(func.count()).select_from(TransactionCategoryCacheModel)
    )
    assert count == 0


def test_cached_classify_empty_description_skips_repo(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.other,
            confidence="low",
            description_normalized="",
            source="fallback",
        )
    )
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    wrapper.repo = MagicMock(spec=TransactionCategoryCacheRepository)
    result = wrapper.classify("")
    assert result.source == "fallback"
    wrapper.repo.get.assert_not_called()
    wrapper.repo.upsert_llm.assert_not_called()


def test_cached_classify_passes_few_shot_to_inner(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.transport,
            confidence="high",
            description_normalized="uber",
            source="llm",
        )
    )
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    examples = [FewShotExample(description="uber pool", category=TransactionCategory.transport)]
    wrapper.classify("Uber", few_shot=examples)
    args, kwargs = inner.classify.call_args
    assert kwargs.get("few_shot") == examples


# ---------------------------------------------------------------------------
# Errors propagate
# ---------------------------------------------------------------------------


def test_cached_classify_propagates_budget_exceeded(integration_db_session):
    from datetime import date
    from decimal import Decimal

    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    inner = MagicMock(spec=TransactionClassifier)
    inner.classify.side_effect = err
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    with pytest.raises(BudgetExceededError):
        wrapper.classify("Algo")


def test_cached_classify_does_not_commit(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="padaria",
            source="llm",
        )
    )
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    wrapper.classify("Padaria")
    integration_db_session.rollback()
    count = integration_db_session.scalar(
        select(func.count()).select_from(TransactionCategoryCacheModel)
    )
    assert count == 0


def test_cached_classify_default_inner_is_real_classifier(integration_db_session):
    wrapper = CachedTransactionClassifier(integration_db_session)
    assert isinstance(wrapper.inner, TransactionClassifier)
    assert wrapper.inner.session is integration_db_session


def test_cached_classify_hit_does_not_call_inner_with_few_shot(integration_db_session):
    """Even with few-shot passed, a cache hit returns immediately."""
    _seed(
        integration_db_session,
        "spotify",
        TransactionCategory.subscriptions,
        CategoryCacheSource.user_correction,
    )
    inner = MagicMock(spec=TransactionClassifier)
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    examples = [FewShotExample(description="netflix", category=TransactionCategory.subscriptions)]
    wrapper.classify("Spotify", few_shot=examples)
    inner.classify.assert_not_called()


def test_cached_classify_miss_user_correction_in_db_is_hit(integration_db_session):
    """A user_correction row in cache must be reused, not re-LLM'd."""
    _seed(
        integration_db_session,
        "padaria",
        TransactionCategory.food,
        CategoryCacheSource.user_correction,
        updated_at=datetime.now(UTC),
    )
    inner = MagicMock(spec=TransactionClassifier)
    inner.classify.side_effect = AssertionError("must not call LLM on cache hit")
    wrapper = CachedTransactionClassifier(integration_db_session, inner=inner)
    result = wrapper.classify("Padaria")
    assert result.source == "cache_user_correction"
    assert result.category is TransactionCategory.food
