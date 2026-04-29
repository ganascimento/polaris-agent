from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.cards.repository import CreditCardPurchaseRepository
from polaris.classification import (
    SubscriptionSubcategorizer,
    apply_subscription_subcategory_to_purchase,
    apply_subscription_subcategory_to_template,
)
from polaris.classification.subscription import _LLMSubscriptionOutput
from polaris.db.enums import (
    CreditCardBrand,
    ExpenseKind,
    LLMProvider,
    SubscriptionSubcategory,
)
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.expenses.repository import FixedExpenseTemplateRepository
from polaris.llm import BudgetExceededError, LLMConfigService, StructuredOutputError


@pytest.fixture(autouse=True)
def _seed_llm_config(integration_db_session):
    LLMConfigService(integration_db_session).save(
        LLMProvider.openai, "gpt-4o-mini", "sk-fake-1234567"
    )
    integration_db_session.flush()
    yield


def _seed_template(
    session: Session, *, description: str = "Netflix", category: str = "subscriptions"
) -> str:
    tid = str(uuid4())
    session.add(
        FixedExpenseTemplateModel(
            id=tid,
            description=description,
            category=category,
            due_day=10,
            default_value=Decimal("50.00"),
            kind=ExpenseKind.recurring,
            active=True,
        )
    )
    session.flush()
    return tid


def _seed_purchase(
    session: Session, *, description: str = "Spotify", category: str = "subscriptions"
) -> str:
    cid = str(uuid4())
    session.add(
        CreditCardModel(
            id=cid,
            nickname=f"Card-{cid[:6]}",
            brand=CreditCardBrand.other,
            active=True,
        )
    )
    pid = str(uuid4())
    session.add(
        CreditCardPurchaseModel(
            id=pid,
            card_id=cid,
            description=description,
            purchase_date=date(2026, 4, 10),
            total_value=Decimal("100.00"),
            monthly_value=Decimal("100.00"),
            installments_total=1,
            first_installment_month="2026-04",
            last_installment_month="2026-04",
            category=category,
        )
    )
    session.flush()
    return pid


# ---------------------------------------------------------------------------
# SubscriptionSubcategorizer
# ---------------------------------------------------------------------------


def test_classify_subscription_streaming(integration_db_session):
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.streaming, confidence="high"
    )
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        result = SubscriptionSubcategorizer(integration_db_session).classify_subscription("Netflix")
    assert result.is_subscription is True
    assert result.subcategory is SubscriptionSubcategory.streaming
    assert result.confidence == "high"
    assert result.description_normalized == "netflix"
    assert result.source == "llm"


def test_classify_subscription_not_subscription(integration_db_session):
    output = _LLMSubscriptionOutput(is_subscription=False, subcategory=None, confidence="medium")
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        result = SubscriptionSubcategorizer(integration_db_session).classify_subscription("Padaria")
    assert result.is_subscription is False
    assert result.subcategory is None
    assert result.source == "llm"


def test_classify_subscription_inconsistent_force_none(integration_db_session):
    """LLM says NOT a subscription but returns a subcategory → service forces None."""
    output = _LLMSubscriptionOutput(
        is_subscription=False, subcategory=SubscriptionSubcategory.streaming, confidence="high"
    )
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        result = SubscriptionSubcategorizer(integration_db_session).classify_subscription("Mercado")
    assert result.is_subscription is False
    assert result.subcategory is None


def test_classify_subscription_no_subcategory_coerce_other(integration_db_session):
    """LLM says IS a subscription but no subcategory → service coerces to other."""
    output = _LLMSubscriptionOutput(is_subscription=True, subcategory=None, confidence="low")
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        result = SubscriptionSubcategorizer(integration_db_session).classify_subscription(
            "Algum app esquisito"
        )
    assert result.is_subscription is True
    assert result.subcategory is SubscriptionSubcategory.other


def test_classify_subscription_structured_output_error_falls_back(integration_db_session):
    err = StructuredOutputError("x", attempts=3, last_error=None, schema=_LLMSubscriptionOutput)
    with patch("polaris.classification.subscription.structured_output", side_effect=err):
        result = SubscriptionSubcategorizer(integration_db_session).classify_subscription("Netflix")
    assert result.is_subscription is False
    assert result.subcategory is None
    assert result.confidence == "low"
    assert result.source == "fallback"
    assert result.description_normalized == "netflix"


def test_classify_subscription_budget_exceeded_propagates(integration_db_session):
    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    with patch("polaris.classification.subscription.structured_output", side_effect=err):
        with pytest.raises(BudgetExceededError):
            SubscriptionSubcategorizer(integration_db_session).classify_subscription("Netflix")


def test_classify_subscription_empty_description_skips_llm(integration_db_session):
    with (
        patch("polaris.classification.subscription.structured_output") as struct_mock,
        patch("polaris.classification.subscription.get_llm") as get_llm_mock,
    ):
        result = SubscriptionSubcategorizer(integration_db_session).classify_subscription("")
    assert result.source == "fallback"
    assert result.is_subscription is False
    struct_mock.assert_not_called()
    get_llm_mock.assert_not_called()


def test_classify_subscription_uses_canonical_function_role(integration_db_session):
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.saas, confidence="high"
    )
    with (
        patch("polaris.classification.subscription.structured_output", return_value=output),
        patch("polaris.classification.subscription.get_llm") as get_llm_mock,
    ):
        get_llm_mock.return_value = MagicMock()
        SubscriptionSubcategorizer(integration_db_session).classify_subscription("ChatGPT")
    args, kwargs = get_llm_mock.call_args
    assert args[0] == "subscription_subcategorizer"


# ---------------------------------------------------------------------------
# apply_subscription_subcategory_to_template
# ---------------------------------------------------------------------------


def test_apply_to_template_writes_subcategory(integration_db_session):
    tid = _seed_template(integration_db_session, description="Netflix", category="subscriptions")
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.streaming, confidence="high"
    )
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        result = apply_subscription_subcategory_to_template(integration_db_session, template_id=tid)
    assert result.is_subscription is True
    assert result.subcategory is SubscriptionSubcategory.streaming
    row = integration_db_session.get(FixedExpenseTemplateModel, tid)
    assert row.subscription_subcategory is SubscriptionSubcategory.streaming


def test_apply_to_template_skips_when_category_not_subscriptions(integration_db_session):
    tid = _seed_template(integration_db_session, description="Aluguel", category="housing")
    with patch("polaris.classification.subscription.structured_output") as struct_mock:
        result = apply_subscription_subcategory_to_template(integration_db_session, template_id=tid)
    assert result.source == "fallback"
    struct_mock.assert_not_called()
    row = integration_db_session.get(FixedExpenseTemplateModel, tid)
    assert row.subscription_subcategory is None


def test_apply_to_template_handles_missing_template(integration_db_session):
    with patch("polaris.classification.subscription.structured_output") as struct_mock:
        result = apply_subscription_subcategory_to_template(
            integration_db_session, template_id="nonexistent"
        )
    assert result.source == "fallback"
    struct_mock.assert_not_called()


def test_apply_to_template_idempotent(integration_db_session):
    tid = _seed_template(integration_db_session, description="Spotify")
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.streaming, confidence="high"
    )
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        apply_subscription_subcategory_to_template(integration_db_session, template_id=tid)
        apply_subscription_subcategory_to_template(integration_db_session, template_id=tid)
    row = integration_db_session.get(FixedExpenseTemplateModel, tid)
    assert row.subscription_subcategory is SubscriptionSubcategory.streaming


def test_apply_to_template_uses_template_description_when_arg_missing(
    integration_db_session,
):
    tid = _seed_template(integration_db_session, description="Notion")
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.saas, confidence="high"
    )
    with patch(
        "polaris.classification.subscription.structured_output", return_value=output
    ) as struct_mock:
        apply_subscription_subcategory_to_template(integration_db_session, template_id=tid)
    human = struct_mock.call_args.args[2][1].content
    assert "notion" in human


def test_apply_to_template_explicit_description_overrides(integration_db_session):
    tid = _seed_template(integration_db_session, description="Notion")
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.saas, confidence="high"
    )
    with patch(
        "polaris.classification.subscription.structured_output", return_value=output
    ) as struct_mock:
        apply_subscription_subcategory_to_template(
            integration_db_session, template_id=tid, description="Override"
        )
    human = struct_mock.call_args.args[2][1].content
    assert "override" in human
    assert "notion" not in human


def test_apply_to_template_does_not_write_when_not_subscription(integration_db_session):
    tid = _seed_template(integration_db_session, description="Mercado")
    output = _LLMSubscriptionOutput(is_subscription=False, subcategory=None, confidence="medium")
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        apply_subscription_subcategory_to_template(integration_db_session, template_id=tid)
    row = integration_db_session.get(FixedExpenseTemplateModel, tid)
    assert row.subscription_subcategory is None


# ---------------------------------------------------------------------------
# apply_subscription_subcategory_to_purchase
# ---------------------------------------------------------------------------


def test_apply_to_purchase_writes_subcategory(integration_db_session):
    pid = _seed_purchase(integration_db_session, description="Spotify", category="subscriptions")
    output = _LLMSubscriptionOutput(
        is_subscription=True, subcategory=SubscriptionSubcategory.streaming, confidence="high"
    )
    with patch("polaris.classification.subscription.structured_output", return_value=output):
        result = apply_subscription_subcategory_to_purchase(integration_db_session, purchase_id=pid)
    assert result.subcategory is SubscriptionSubcategory.streaming
    row = integration_db_session.get(CreditCardPurchaseModel, pid)
    assert row.subscription_subcategory is SubscriptionSubcategory.streaming


def test_apply_to_purchase_skips_when_category_not_subscriptions(integration_db_session):
    pid = _seed_purchase(integration_db_session, description="iPhone", category="other")
    with patch("polaris.classification.subscription.structured_output") as struct_mock:
        result = apply_subscription_subcategory_to_purchase(integration_db_session, purchase_id=pid)
    assert result.source == "fallback"
    struct_mock.assert_not_called()
    row = integration_db_session.get(CreditCardPurchaseModel, pid)
    assert row.subscription_subcategory is None


def test_apply_to_purchase_handles_missing(integration_db_session):
    with patch("polaris.classification.subscription.structured_output") as struct_mock:
        result = apply_subscription_subcategory_to_purchase(
            integration_db_session, purchase_id="nope"
        )
    assert result.source == "fallback"
    struct_mock.assert_not_called()


# ---------------------------------------------------------------------------
# Repository methods
# ---------------------------------------------------------------------------


def test_template_repo_set_subscription_subcategory_writes(integration_db_session):
    tid = _seed_template(integration_db_session)
    repo = FixedExpenseTemplateRepository(integration_db_session)
    repo.set_subscription_subcategory(tid, SubscriptionSubcategory.gym)
    row = integration_db_session.get(FixedExpenseTemplateModel, tid)
    assert row.subscription_subcategory is SubscriptionSubcategory.gym


def test_template_repo_set_subscription_subcategory_clears_with_none(
    integration_db_session,
):
    tid = _seed_template(integration_db_session)
    repo = FixedExpenseTemplateRepository(integration_db_session)
    repo.set_subscription_subcategory(tid, SubscriptionSubcategory.gym)
    repo.set_subscription_subcategory(tid, None)
    row = integration_db_session.get(FixedExpenseTemplateModel, tid)
    assert row.subscription_subcategory is None


def test_template_repo_set_subscription_subcategory_noop_when_id_missing(
    integration_db_session,
):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    repo.set_subscription_subcategory("nope", SubscriptionSubcategory.gym)


def test_template_repo_find_by_id_returns_entity(integration_db_session):
    tid = _seed_template(integration_db_session, description="Netflix")
    repo = FixedExpenseTemplateRepository(integration_db_session)
    entity = repo.find_by_id(tid)
    assert entity is not None
    assert entity.description == "Netflix"


def test_template_repo_find_by_id_none_when_missing(integration_db_session):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    assert repo.find_by_id("nope") is None


def test_purchase_repo_set_subscription_subcategory_writes(integration_db_session):
    pid = _seed_purchase(integration_db_session)
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.set_subscription_subcategory(pid, SubscriptionSubcategory.saas)
    row = integration_db_session.get(CreditCardPurchaseModel, pid)
    assert row.subscription_subcategory is SubscriptionSubcategory.saas


def test_purchase_repo_set_subscription_subcategory_clears_with_none(
    integration_db_session,
):
    pid = _seed_purchase(integration_db_session)
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.set_subscription_subcategory(pid, SubscriptionSubcategory.saas)
    repo.set_subscription_subcategory(pid, None)
    row = integration_db_session.get(CreditCardPurchaseModel, pid)
    assert row.subscription_subcategory is None


def test_purchase_repo_set_subscription_subcategory_noop_when_id_missing(
    integration_db_session,
):
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.set_subscription_subcategory("nope", SubscriptionSubcategory.saas)


def test_purchase_repo_find_by_id_returns_entity(integration_db_session):
    pid = _seed_purchase(integration_db_session, description="Spotify")
    repo = CreditCardPurchaseRepository(integration_db_session)
    entity = repo.find_by_id(pid)
    assert entity is not None
    assert entity.description == "Spotify"


def test_purchase_repo_find_by_id_none_when_missing(integration_db_session):
    repo = CreditCardPurchaseRepository(integration_db_session)
    assert repo.find_by_id("nope") is None
