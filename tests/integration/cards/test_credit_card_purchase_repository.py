from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.repository import CreditCardPurchaseRepository
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel


def _entity(
    description: str,
    *,
    card_id: str,
    installments_total: int = 12,
    first_installment_month: str = "2026-01",
    last_installment_month: str = "2026-12",
    monthly_value: Decimal = Decimal("100"),
    purchase_id: str | None = None,
) -> CreditCardPurchase:
    return CreditCardPurchase(
        id=purchase_id,
        card_id=card_id,
        description=description,
        purchase_date=date.fromisoformat(first_installment_month + "-01"),
        total_value=monthly_value * installments_total,
        monthly_value=monthly_value,
        installments_total=installments_total,
        first_installment_month=first_installment_month,
        last_installment_month=last_installment_month,
        subscription_subcategory=None,
    )


def test_upsert_creates_purchase(integration_db_session: Session, card_id: str):
    repo = CreditCardPurchaseRepository(integration_db_session)
    saved = repo.upsert(_entity("iPhone", card_id=card_id))
    assert saved.id is not None
    assert saved.description == "iPhone"


def test_upsert_idempotent(integration_db_session: Session, card_id: str):
    repo = CreditCardPurchaseRepository(integration_db_session)
    first = repo.upsert(_entity("iPhone", card_id=card_id))
    second = repo.upsert(_entity("iphone", card_id=card_id))
    assert first.id == second.id
    count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardPurchaseModel)
    )
    assert count == 1


def test_upsert_updates_existing(integration_db_session: Session, card_id: str):
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.upsert(_entity("iPhone", card_id=card_id, last_installment_month="2026-12"))
    updated = repo.upsert(
        _entity("iPhone", card_id=card_id, last_installment_month="2027-01")
    )
    assert updated.last_installment_month == "2027-01"


def test_find_exact_matches_lower(integration_db_session: Session, card_id: str):
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.upsert(_entity("iPhone", card_id=card_id))
    found = repo.find_exact(card_id, "iphone", 12, "2026-01")
    assert found is not None
    assert found.description == "iPhone"


def test_find_exact_returns_none_when_card_differs(
    integration_db_session: Session, card_id: str
):
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.upsert(_entity("iPhone", card_id=card_id))
    assert repo.find_exact("other-card", "iphone", 12, "2026-01") is None


def test_list_by_card(integration_db_session: Session, card_id: str):
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.upsert(_entity("iPhone", card_id=card_id))
    repo.upsert(_entity("Mac", card_id=card_id))
    purchases = repo.list_by_card(card_id)
    assert {p.description for p in purchases} == {"iPhone", "Mac"}


def test_list_by_card_and_installments(
    integration_db_session: Session, card_id: str
):
    repo = CreditCardPurchaseRepository(integration_db_session)
    repo.upsert(_entity("iPhone", card_id=card_id, installments_total=12))
    repo.upsert(
        _entity(
            "Coffee",
            card_id=card_id,
            installments_total=1,
            first_installment_month="2026-05",
            last_installment_month="2026-05",
        )
    )
    twelve = repo.list_by_card_and_installments(card_id, 12)
    assert {p.description for p in twelve} == {"iPhone"}
    one = repo.list_by_card_and_installments(card_id, 1)
    assert {p.description for p in one} == {"Coffee"}


def test_save_updates_existing_by_id(
    integration_db_session: Session, card_id: str
):
    repo = CreditCardPurchaseRepository(integration_db_session)
    saved = repo.upsert(_entity("iPhone", card_id=card_id))
    saved.last_installment_month = "2027-06"
    updated = repo.save(saved)
    assert updated.id == saved.id
    assert updated.last_installment_month == "2027-06"
