from sqlalchemy.orm import Session

from polaris.cards.domain.credit_card import CreditCard
from polaris.cards.repository import CreditCardRepository
from polaris.db.enums import CreditCardBrand
from polaris.db.models.credit_card import CreditCardModel


def _entity(
    nickname: str,
    *,
    last_four: str | None = "1234",
    closing_day: int | None = 10,
    card_id: str | None = None,
    active: bool = True,
) -> CreditCard:
    return CreditCard(
        id=card_id,
        nickname=nickname,
        last_four_digits=last_four,
        brand=CreditCardBrand.visa,
        closing_day=closing_day,
        active=active,
    )


def _seed_card(session: Session, **kwargs) -> CreditCardModel:
    """Use the model directly to seed cards with arbitrary last_four_digits
    (UNIQUE prevents duplicates via the repo when partial-index NOT NULL fires)."""
    defaults = dict(
        nickname=kwargs.get("nickname", "Card"),
        last_four_digits=kwargs.get("last_four_digits"),
        brand=kwargs.get("brand", CreditCardBrand.visa),
        closing_day=kwargs.get("closing_day"),
        active=kwargs.get("active", True),
    )
    row = CreditCardModel(**defaults)
    session.add(row)
    session.flush()
    return row


def test_upsert_creates_card(integration_db_session: Session):
    repo = CreditCardRepository(integration_db_session)
    saved = repo.upsert(_entity("Personal"))
    assert saved.id is not None
    assert saved.nickname == "Personal"


def test_upsert_updates_existing_by_nickname(integration_db_session: Session):
    repo = CreditCardRepository(integration_db_session)
    first = repo.upsert(_entity("Personal", closing_day=10))
    second = repo.upsert(_entity("Personal", closing_day=20))
    assert first.id == second.id
    assert second.closing_day == 20


def test_find_by_last_four_returns_all_matches(integration_db_session: Session):
    """`uq_credit_card_last_four` is partial (NOT NULL) — same digits across
    cards are forbidden. Using NULL for one and "1234" for another lets us
    test the find-by-last-four path returns 1 match."""
    _seed_card(
        integration_db_session, nickname="Card-A", last_four_digits="1234"
    )
    _seed_card(integration_db_session, nickname="Card-B", last_four_digits=None)
    repo = CreditCardRepository(integration_db_session)
    cards = repo.find_by_last_four("1234")
    assert len(cards) == 1
    assert cards[0].nickname == "Card-A"


def test_find_by_last_four_none_when_no_match(integration_db_session: Session):
    repo = CreditCardRepository(integration_db_session)
    repo.upsert(_entity("Personal", last_four="1234"))
    assert repo.find_by_last_four("9999") == []


def test_find_by_id(integration_db_session: Session):
    repo = CreditCardRepository(integration_db_session)
    saved = repo.upsert(_entity("Personal"))
    found = repo.find_by_id(saved.id)
    assert found is not None
    assert found.nickname == "Personal"


def test_find_by_id_none_when_missing(integration_db_session: Session):
    repo = CreditCardRepository(integration_db_session)
    assert repo.find_by_id("nonexistent") is None


def test_save_updates_existing_card(integration_db_session: Session):
    repo = CreditCardRepository(integration_db_session)
    saved = repo.upsert(_entity("Personal", closing_day=None))
    saved.closing_day = 15
    persisted = repo.save(saved)
    assert persisted.closing_day == 15
    assert persisted.id == saved.id
