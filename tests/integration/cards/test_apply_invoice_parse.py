from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.cards.repository import (
    CreditCardPurchaseRepository,
    CreditCardRepository,
)
from polaris.cards.service import CardsService
from polaris.db.enums import CreditCardBrand, InvoiceStatus
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.ingestion.parsers.invoice import (
    InvoiceParseResult,
    ParsedInvoiceHeader,
    ParsedInvoiceLine,
)


class FixedEmbedder:
    """Embedder where unrelated descriptions are orthogonal — exact match only."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def _vec(self, text: str) -> list[float]:
        h = abs(hash(text))
        vec = [0.0] * 64
        vec[h % 64] = 1.0
        return vec


@pytest.fixture()
def service(integration_db_session: Session) -> CardsService:
    return CardsService(integration_db_session, embedder=FixedEmbedder())


@pytest.fixture()
def card_with_last_four(integration_db_session: Session) -> CreditCardModel:
    repo = CreditCardRepository(integration_db_session)
    saved = repo.upsert(
        type(saved_card_entity := _card_entity("Personal", "1234"))(**saved_card_entity.__dict__)
    )
    # Translate back to ORM row for tests that need the model object.
    return integration_db_session.get(CreditCardModel, saved.id)


def _card_entity(nickname: str, last_four: str | None, *, closing_day: int | None = None):
    from polaris.cards.domain.credit_card import CreditCard

    return CreditCard(
        id=None,
        nickname=nickname,
        last_four_digits=last_four,
        brand=CreditCardBrand.visa,
        closing_day=closing_day,
        active=True,
    )


def _line(
    description: str,
    *,
    value: Decimal = Decimal("100"),
    installment_current: int = 1,
    installments_total: int = 12,
    last_installment_month: str = "2026-12",
) -> ParsedInvoiceLine:
    return ParsedInvoiceLine(
        description=description,
        value=value,
        installment_current=installment_current,
        installments_total=installments_total,
        last_installment_month=last_installment_month,
        raw_description=description,
    )


def _parse(
    *lines: ParsedInvoiceLine,
    last_four: str | None = "1234",
    reference_month: str | None = "2026-01",
    closing_date: date | None = date(2026, 1, 25),
    due_date: date | None = date(2026, 2, 5),
    total_value: Decimal | None = Decimal("0"),
) -> InvoiceParseResult:
    return InvoiceParseResult(
        header=ParsedInvoiceHeader(
            last_four_digits=last_four,
            reference_month=reference_month,
            closing_date=closing_date,
            due_date=due_date,
            total_value=total_value,
        ),
        lines=list(lines),
        flagged=[],
        total_input_lines=len(lines),
    )


def _seed_card(
    session: Session,
    *,
    nickname: str,
    last_four: str | None,
    closing_day: int | None = None,
) -> str:
    repo = CreditCardRepository(session)
    saved = repo.upsert(_card_entity(nickname, last_four, closing_day=closing_day))
    return saved.id


def test_creates_invoice_purchases_lines_for_new_invoice(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    result = service.apply_invoice_parse(
        _parse(_line("iPhone", installments_total=12, installment_current=1)),
        ingestion_id=ingestion_id,
    )
    assert result.invoice is not None
    assert result.invoice.status == InvoiceStatus.draft
    assert len(result.created_purchases) == 1
    assert result.created_purchases[0].description == "iPhone"
    assert len(result.created_lines) == 1
    assert result.pending_questions == []


def test_matches_existing_purchase_for_subsequent_installment(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")

    # First invoice: installment 1, ref 2026-01
    service.apply_invoice_parse(
        _parse(
            _line(
                "iPhone",
                installments_total=12,
                installment_current=1,
                last_installment_month="2026-12",
            )
        ),
        ingestion_id=ingestion_id,
    )

    # Second invoice: installment 2, ref 2026-02 — should match the existing purchase
    result = service.apply_invoice_parse(
        _parse(
            _line(
                "iPhone",
                installments_total=12,
                installment_current=2,
                last_installment_month="2026-12",
            ),
            reference_month="2026-02",
            closing_date=date(2026, 2, 25),
            due_date=date(2026, 3, 5),
        ),
        ingestion_id=ingestion_id,
    )
    assert len(result.matched_purchases) == 1
    assert len(result.created_purchases) == 0
    purchase_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardPurchaseModel)
    )
    assert purchase_count == 1


def test_re_upload_does_not_duplicate(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    parse = _parse(
        _line(
            "iPhone",
            installments_total=12,
            installment_current=1,
            last_installment_month="2026-12",
        ),
        _line(
            "Coffee",
            installments_total=1,
            installment_current=1,
            last_installment_month="2026-01",
        ),
    )
    service.apply_invoice_parse(parse, ingestion_id=ingestion_id)
    service.apply_invoice_parse(parse, ingestion_id=ingestion_id)
    invoice_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardInvoiceModel)
    )
    purchase_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardPurchaseModel)
    )
    line_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardInvoiceLineModel)
    )
    assert invoice_count == 1
    assert purchase_count == 2
    assert line_count == 2


def test_pending_question_when_card_not_found(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    result = service.apply_invoice_parse(
        _parse(_line("iPhone"), last_four="9999"),
        ingestion_id=ingestion_id,
    )
    assert len(result.pending_questions) == 1
    assert result.pending_questions[0].kind == "card_not_found"
    assert result.invoice is None
    assert result.created_purchases == []
    invoice_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardInvoiceModel)
    )
    assert invoice_count == 0


def test_pending_question_when_last_four_missing(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    result = service.apply_invoice_parse(
        _parse(_line("iPhone"), last_four=None),
        ingestion_id=ingestion_id,
    )
    assert result.pending_questions[0].kind == "card_not_found"


def test_pending_question_when_card_ambiguous(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    """Two cards with the same last_four digits trigger the ambiguity branch.

    The partial UNIQUE on `last_four_digits` rejects duplicates via the ORM,
    so we bypass with a direct insert.
    """
    integration_db_session.add(
        CreditCardModel(
            nickname="Card-A",
            last_four_digits="1234",
            brand=CreditCardBrand.visa,
            closing_day=10,
            active=True,
        )
    )
    integration_db_session.flush()
    # Disable the partial UNIQUE temporarily by raw insert; SQLite still
    # enforces it. Workaround: insert with NULL then update — but UNIQUE will
    # still fail. Cleanest path: drop the index for the test.
    integration_db_session.execute(
        select(CreditCardModel)
    )  # no-op: keep linter happy
    # Drop and recreate without UNIQUE so we can simulate ambiguity.
    integration_db_session.execute(
        __import__("sqlalchemy").text("DROP INDEX IF EXISTS uq_credit_card_last_four")
    )
    integration_db_session.add(
        CreditCardModel(
            nickname="Card-B",
            last_four_digits="1234",
            brand=CreditCardBrand.visa,
            closing_day=10,
            active=True,
        )
    )
    integration_db_session.flush()

    result = service.apply_invoice_parse(
        _parse(_line("iPhone")), ingestion_id=ingestion_id
    )
    assert result.pending_questions[0].kind == "card_ambiguous"
    assert len(result.pending_questions[0].candidates) == 2
    assert result.invoice is None


def test_selected_card_id_bypasses_last_four_ambiguity(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    integration_db_session.execute(
        __import__("sqlalchemy").text("DROP INDEX IF EXISTS uq_credit_card_last_four")
    )
    card_a = _seed_card(integration_db_session, nickname="Card-A", last_four="1234")
    card_b = _seed_card(integration_db_session, nickname="Card-B", last_four="1234")

    result = service.apply_invoice_parse(
        _parse(_line("iPhone")),
        ingestion_id=ingestion_id,
        selected_card_id=card_b,
    )

    assert result.pending_questions == []
    assert result.invoice is not None
    assert result.invoice.card_id == card_b
    assert result.invoice.card_id != card_a


def test_pending_question_when_match_ambiguous(
    integration_db_session: Session, ingestion_id: str
):
    card_id = _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    purchase_repo = CreditCardPurchaseRepository(integration_db_session)
    from polaris.cards.domain.credit_card_purchase import CreditCardPurchase

    for desc in ("Mac mini m2", "Mac studio m2"):
        purchase_repo.upsert(
            CreditCardPurchase(
                id=None,
                card_id=card_id,
                description=desc,
                purchase_date=date(2026, 1, 1),
                total_value=Decimal("12000"),
                monthly_value=Decimal("1000"),
                installments_total=12,
                first_installment_month="2026-01",
                last_installment_month="2026-12",
                subscription_subcategory=None,
            )
        )

    class AmbiguousEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            mapping = {
                "Mac": [1.0, 0.0],
                "Mac mini m2": [0.78, 0.6258],
                "Mac studio m2": [0.76, 0.6499],
            }
            return [mapping[t] for t in texts]

    svc = CardsService(integration_db_session, embedder=AmbiguousEmbedder())
    result = svc.apply_invoice_parse(
        _parse(
            _line(
                "Mac",
                value=Decimal("1000"),
                installments_total=12,
                installment_current=1,
                last_installment_month="2026-12",
            )
        ),
        ingestion_id=ingestion_id,
    )
    assert any(pq.kind == "ambiguous_match" for pq in result.pending_questions)
    # Ambiguous lines do not persist new purchases or lines for that line.
    line_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardInvoiceLineModel)
    )
    assert line_count == 0


def test_populates_card_closing_day_when_null(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    card_id = _seed_card(
        integration_db_session, nickname="Personal", last_four="1234", closing_day=None
    )
    result = service.apply_invoice_parse(
        _parse(
            _line("iPhone"),
            closing_date=date(2026, 1, 25),
        ),
        ingestion_id=ingestion_id,
    )
    assert result.card_closing_day_set is True
    persisted = integration_db_session.get(CreditCardModel, card_id)
    assert persisted is not None
    assert persisted.closing_day == 25


def test_does_not_overwrite_existing_closing_day(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    card_id = _seed_card(
        integration_db_session, nickname="Personal", last_four="1234", closing_day=10
    )
    result = service.apply_invoice_parse(
        _parse(
            _line("iPhone"),
            closing_date=date(2026, 1, 25),  # day 25 ≠ existing 10
        ),
        ingestion_id=ingestion_id,
    )
    assert result.card_closing_day_set is False
    persisted = integration_db_session.get(CreditCardModel, card_id)
    assert persisted.closing_day == 10  # unchanged


def test_updates_last_installment_month_on_match(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    # First upload says 12 installments ending 2026-12.
    service.apply_invoice_parse(
        _parse(
            _line(
                "iPhone",
                installments_total=12,
                installment_current=1,
                last_installment_month="2026-12",
            )
        ),
        ingestion_id=ingestion_id,
    )
    # Second upload reports a longer end month — purchase entity should update.
    service.apply_invoice_parse(
        _parse(
            _line(
                "iPhone",
                installments_total=12,
                installment_current=2,
                last_installment_month="2027-01",  # different
            ),
            reference_month="2026-02",
            closing_date=date(2026, 2, 25),
            due_date=date(2026, 3, 5),
        ),
        ingestion_id=ingestion_id,
    )
    purchase = integration_db_session.scalars(
        select(CreditCardPurchaseModel)
    ).one()
    assert purchase.last_installment_month == "2027-01"


def test_does_not_commit(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    service.apply_invoice_parse(
        _parse(_line("iPhone")), ingestion_id=ingestion_id
    )
    integration_db_session.rollback()
    invoice_count = integration_db_session.scalar(
        select(func.count()).select_from(CreditCardInvoiceModel)
    )
    assert invoice_count == 0


def test_status_draft_for_new_invoice(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    result = service.apply_invoice_parse(
        _parse(_line("iPhone")), ingestion_id=ingestion_id
    )
    assert result.invoice.status == InvoiceStatus.draft


def test_preserves_status_closed_on_re_upload(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    result = service.apply_invoice_parse(
        _parse(_line("iPhone")), ingestion_id=ingestion_id
    )
    assert result.invoice is not None
    invoice_row = integration_db_session.get(
        CreditCardInvoiceModel, result.invoice.id
    )
    invoice_row.status = InvoiceStatus.closed
    integration_db_session.flush()

    service.apply_invoice_parse(_parse(_line("iPhone")), ingestion_id=ingestion_id)
    refreshed = integration_db_session.get(CreditCardInvoiceModel, result.invoice.id)
    assert refreshed.status == InvoiceStatus.closed


def test_pending_question_when_reference_month_missing(
    integration_db_session: Session, ingestion_id: str, service: CardsService
):
    _seed_card(integration_db_session, nickname="Personal", last_four="1234")
    result = service.apply_invoice_parse(
        _parse(_line("iPhone"), reference_month=None),
        ingestion_id=ingestion_id,
    )
    assert any(pq.kind == "missing_reference_month" for pq in result.pending_questions)
    assert result.invoice is None
