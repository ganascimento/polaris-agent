from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from polaris.classification import (
    CachedTransactionClassifier,
    CategoryCacheSource,
    ClassificationResult,
    FewShotEnabledClassifier,
    FewShotExample,
    TransactionCategory,
    TransactionCategoryCacheRepository,
)
from polaris.config import get_settings
from polaris.db.models.transaction_category_cache import TransactionCategoryCacheModel
from polaris.llm import BudgetExceededError


def _seed(session, description, category, source, *, updated_at=None):
    row = TransactionCategoryCacheModel(
        description_normalized=description,
        category=category.value,
        source=source,
    )
    if updated_at is not None:
        row.updated_at = updated_at
        row.created_at = updated_at
    session.add(row)
    session.flush()


def _stub_inner(result: ClassificationResult) -> MagicMock:
    inner = MagicMock(spec=CachedTransactionClassifier)
    inner.classify.return_value = result
    return inner


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Resolution of k
# ---------------------------------------------------------------------------


def test_few_shot_classifier_uses_default_k_from_settings(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner)
    wrapper.classify("X")
    args, kwargs = inner.classify.call_args
    assert kwargs.get("few_shot") == []
    assert wrapper.k == get_settings().classifier_few_shot_k


def test_few_shot_classifier_uses_explicit_k(integration_db_session, monkeypatch):
    base = datetime.now(UTC) - timedelta(days=10)
    for i in range(10):
        _seed(
            integration_db_session,
            f"d{i}",
            TransactionCategory.food,
            CategoryCacheSource.user_correction,
            updated_at=base + timedelta(hours=i),
        )
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=5)
    wrapper.classify("X")
    kwargs = inner.classify.call_args.kwargs
    assert len(kwargs["few_shot"]) == 5


def test_few_shot_classifier_settings_env_override(integration_db_session, monkeypatch):
    monkeypatch.setenv("CLASSIFIER_FEW_SHOT_K", "3")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner)
    assert wrapper.k == 3


# ---------------------------------------------------------------------------
# Behavior
# ---------------------------------------------------------------------------


def test_few_shot_classifier_passes_examples_to_inner(integration_db_session):
    base = datetime.now(UTC) - timedelta(days=2)
    _seed(
        integration_db_session,
        "uber",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
        updated_at=base,
    )
    _seed(
        integration_db_session,
        "netflix",
        TransactionCategory.subscriptions,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=1),
    )
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=10)
    wrapper.classify("Anything")
    examples: list[FewShotExample] = inner.classify.call_args.kwargs["few_shot"]
    descs = [ex.description for ex in examples]
    assert set(descs) == {"uber", "netflix"}


def test_few_shot_classifier_excludes_llm_source(integration_db_session):
    base = datetime.now(UTC) - timedelta(days=2)
    for i in range(3):
        _seed(
            integration_db_session,
            f"l{i}",
            TransactionCategory.food,
            CategoryCacheSource.llm,
            updated_at=base + timedelta(hours=i),
        )
    _seed(
        integration_db_session,
        "u1",
        TransactionCategory.transport,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=10),
    )
    _seed(
        integration_db_session,
        "u2",
        TransactionCategory.health,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=11),
    )
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=10)
    wrapper.classify("Anything")
    examples = inner.classify.call_args.kwargs["few_shot"]
    descs = {ex.description for ex in examples}
    assert descs == {"u1", "u2"}


def test_few_shot_classifier_recent_first(integration_db_session):
    base = datetime.now(UTC) - timedelta(days=2)
    _seed(
        integration_db_session,
        "a",
        TransactionCategory.food,
        CategoryCacheSource.user_correction,
        updated_at=base,
    )
    _seed(
        integration_db_session,
        "b",
        TransactionCategory.food,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=2),
    )
    _seed(
        integration_db_session,
        "c",
        TransactionCategory.food,
        CategoryCacheSource.user_correction,
        updated_at=base + timedelta(hours=1),
    )
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=10)
    wrapper.classify("Anything")
    descs = [ex.description for ex in inner.classify.call_args.kwargs["few_shot"]]
    assert descs == ["b", "c", "a"]


def test_few_shot_classifier_propagates_result(integration_db_session):
    expected = ClassificationResult(
        category=TransactionCategory.food,
        confidence="high",
        description_normalized="padaria",
        source="llm",
    )
    inner = _stub_inner(expected)
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=0)
    result = wrapper.classify("Padaria")
    assert result is expected


def test_few_shot_classifier_propagates_budget_exceeded(integration_db_session):
    from datetime import date
    from decimal import Decimal

    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    inner = MagicMock(spec=CachedTransactionClassifier)
    inner.classify.side_effect = err
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=0)
    with pytest.raises(BudgetExceededError):
        wrapper.classify("Algo")


def test_few_shot_classifier_does_not_persist(integration_db_session):
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=0)
    wrapper.classify("X")
    integration_db_session.rollback()
    from sqlalchemy import func, select

    count = integration_db_session.scalar(
        select(func.count()).select_from(TransactionCategoryCacheModel)
    )
    assert count == 0


def test_few_shot_classifier_calls_build_each_classify(integration_db_session):
    """Adding correction between two classifies must update few-shot for the second."""
    inner = _stub_inner(
        ClassificationResult(
            category=TransactionCategory.food,
            confidence="high",
            description_normalized="x",
            source="llm",
        )
    )
    wrapper = FewShotEnabledClassifier(integration_db_session, inner=inner, k=10)
    wrapper.classify("A")
    first_few_shot = inner.classify.call_args.kwargs["few_shot"]
    assert first_few_shot == []

    repo = TransactionCategoryCacheRepository(integration_db_session)
    repo.upsert_user_correction("uber", TransactionCategory.transport)

    wrapper.classify("B")
    second_few_shot = inner.classify.call_args.kwargs["few_shot"]
    assert len(second_few_shot) == 1
    assert second_few_shot[0].description == "uber"


def test_few_shot_classifier_default_inner_is_cached(integration_db_session):
    wrapper = FewShotEnabledClassifier(integration_db_session, k=0)
    assert isinstance(wrapper.inner, CachedTransactionClassifier)


def test_settings_classifier_few_shot_k_default(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.delenv("CLASSIFIER_FEW_SHOT_K", raising=False)
    get_settings.cache_clear()
    assert get_settings().classifier_few_shot_k == 10


def test_settings_classifier_few_shot_k_zero_valid(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("CLASSIFIER_FEW_SHOT_K", "0")
    get_settings.cache_clear()
    assert get_settings().classifier_few_shot_k == 0


def test_settings_classifier_few_shot_k_negative_invalid(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("CLASSIFIER_FEW_SHOT_K", "-1")
    get_settings.cache_clear()
    from polaris.config.settings import Settings

    with pytest.raises(ValidationError):
        Settings()


def test_settings_classifier_few_shot_k_above_cap_invalid(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("CLASSIFIER_FEW_SHOT_K", "100")
    get_settings.cache_clear()
    from polaris.config.settings import Settings

    with pytest.raises(ValidationError):
        Settings()
