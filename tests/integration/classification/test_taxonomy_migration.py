from datetime import date
from decimal import Decimal

from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.repository import CreditCardPurchaseRepository
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel


def test_credit_card_purchase_category_column_exists(integration_db_engine: Engine):
    columns = inspect(integration_db_engine).get_columns("credit_card_purchase")
    by_name = {c["name"]: c for c in columns}
    assert "category" in by_name
    col = by_name["category"]
    assert col["nullable"] is False
    default = col.get("default")
    if default is not None:
        rendered = str(default).replace("'", "").strip()
        assert rendered == "other"


def test_credit_card_purchase_default_category_is_other(
    integration_db_session: Session, card_id: str
):
    integration_db_session.execute(
        text(
            "INSERT INTO credit_card_purchase ("
            "id, card_id, description, purchase_date, total_value, monthly_value, "
            "installments_total, first_installment_month, last_installment_month"
            ") VALUES (:id, :card_id, :desc, :pd, :tv, :mv, :it, :fim, :lim)"
        ),
        {
            "id": "p1",
            "card_id": card_id,
            "desc": "test",
            "pd": "2026-04-10",
            "tv": "100.00",
            "mv": "100.00",
            "it": 1,
            "fim": "2026-04",
            "lim": "2026-04",
        },
    )
    row = integration_db_session.execute(
        text("SELECT category FROM credit_card_purchase WHERE id='p1'")
    ).scalar_one()
    assert row == "other"


def test_credit_card_purchase_category_persists_roundtrip(
    integration_db_session: Session, card_id: str
):
    repo = CreditCardPurchaseRepository(integration_db_session)
    saved = repo.upsert(
        CreditCardPurchase(
            id=None,
            card_id=card_id,
            description="Whole Foods",
            purchase_date=date(2026, 4, 10),
            total_value=Decimal("100.00"),
            monthly_value=Decimal("100.00"),
            installments_total=1,
            first_installment_month="2026-04",
            last_installment_month="2026-04",
            subscription_subcategory=None,
            category="food",
        )
    )
    assert saved.category == "food"
    row = integration_db_session.get(CreditCardPurchaseModel, saved.id)
    assert row is not None
    assert row.category == "food"


def test_credit_card_purchase_reupload_preserves_existing_category(
    integration_db_session: Session, card_id: str
):
    repo = CreditCardPurchaseRepository(integration_db_session)
    first = repo.upsert(
        CreditCardPurchase(
            id=None,
            card_id=card_id,
            description="Whole Foods",
            purchase_date=date(2026, 4, 10),
            total_value=Decimal("100.00"),
            monthly_value=Decimal("100.00"),
            installments_total=1,
            first_installment_month="2026-04",
            last_installment_month="2026-04",
            subscription_subcategory=None,
            category="food",
        )
    )
    assert first.category == "food"

    # Re-upload with parser default "other" — must NOT downgrade existing "food".
    second = repo.upsert(
        CreditCardPurchase(
            id=None,
            card_id=card_id,
            description="Whole Foods",
            purchase_date=date(2026, 4, 10),
            total_value=Decimal("100.00"),
            monthly_value=Decimal("100.00"),
            installments_total=1,
            first_installment_month="2026-04",
            last_installment_month="2026-04",
            subscription_subcategory=None,
            category="other",
        )
    )
    assert second.id == first.id
    assert second.category == "food"
    row = integration_db_session.get(CreditCardPurchaseModel, first.id)
    assert row.category == "food"
