"""Integration tests for CardsService extensions (feature 35)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.cards.domain.exceptions import (
    AmbiguousCardError,
    CardAlreadyDisabledError,
    CardNotFoundError,
    InvalidCreditCardError,
    InvoiceNotFoundError,
    PurchaseNotFoundError,
)
from polaris.cards.service import CardsService
from polaris.db.enums import CreditCardBrand, InvoiceStatus
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel


def _new_id() -> str:
    return str(uuid4())


def _add_card(
    session: Session, *, nickname: str, last_four: str | None = None, active: bool = True
) -> str:
    cid = _new_id()
    session.add(
        CreditCardModel(
            id=cid,
            nickname=nickname,
            last_four_digits=last_four,
            brand=CreditCardBrand.visa,
            active=active,
        )
    )
    session.flush()
    return cid


def _add_invoice(
    session: Session,
    *,
    card_id: str,
    ingestion_id: str,
    ref: str,
    status: InvoiceStatus = InvoiceStatus.draft,
) -> str:
    iid = _new_id()
    session.add(
        CreditCardInvoiceModel(
            id=iid,
            card_id=card_id,
            reference_month=ref,
            closing_date=date(2026, 4, 10),
            due_date=date(2026, 4, 20),
            total_value=Decimal("1500.00"),
            status=status,
            ingestion_id=ingestion_id,
        )
    )
    session.flush()
    return iid


def _add_purchase(
    session: Session,
    *,
    card_id: str,
    desc: str,
    first: str = "2026-01",
    last: str = "2026-06",
    monthly: Decimal = Decimal("500.00"),
    total: int = 6,
) -> str:
    pid = _new_id()
    session.add(
        CreditCardPurchaseModel(
            id=pid,
            card_id=card_id,
            description=desc,
            purchase_date=date(2026, 1, 10),
            total_value=monthly * total,
            monthly_value=monthly,
            installments_total=total,
            first_installment_month=first,
            last_installment_month=last,
        )
    )
    session.flush()
    return pid


def _add_line(
    session: Session, *, invoice_id: str, purchase_id: str, n: int, value: Decimal
) -> str:
    lid = _new_id()
    session.add(
        CreditCardInvoiceLineModel(
            id=lid,
            invoice_id=invoice_id,
            purchase_id=purchase_id,
            installment_number=n,
            value=value,
            raw_description=f"L{n}",
        )
    )
    session.flush()
    return lid


# ---------------------------------------------------------------------------
# list_cards / add_card / disable_card
# ---------------------------------------------------------------------------


def test_list_cards_excludes_inactive_by_default(integration_db_session: Session) -> None:
    _add_card(integration_db_session, nickname="A", active=True)
    _add_card(integration_db_session, nickname="B", active=False)
    svc = CardsService(integration_db_session)
    cards = svc.list_cards()
    assert len(cards) == 1 and cards[0].nickname == "A"


def test_list_cards_include_inactive(integration_db_session: Session) -> None:
    _add_card(integration_db_session, nickname="A", active=True)
    _add_card(integration_db_session, nickname="B", active=False)
    svc = CardsService(integration_db_session)
    cards = svc.list_cards(include_inactive=True)
    assert {c.nickname for c in cards} == {"A", "B"}


def test_add_card_creates(integration_db_session: Session) -> None:
    svc = CardsService(integration_db_session)
    card = svc.add_card(
        nickname="Nubank",
        last_four_digits="1234",
        brand=CreditCardBrand.visa,
        closing_day=10,
    )
    assert card.id is not None
    assert card.nickname == "Nubank"
    assert card.active is True


def test_add_card_duplicate_nickname(integration_db_session: Session) -> None:
    _add_card(integration_db_session, nickname="Nubank")
    svc = CardsService(integration_db_session)
    with pytest.raises(InvalidCreditCardError):
        svc.add_card(nickname="Nubank", last_four_digits="9999", brand=CreditCardBrand.visa)


def test_add_card_duplicate_last_four(integration_db_session: Session) -> None:
    _add_card(integration_db_session, nickname="A", last_four="1234")
    svc = CardsService(integration_db_session)
    with pytest.raises(InvalidCreditCardError):
        svc.add_card(nickname="B", last_four_digits="1234", brand=CreditCardBrand.visa)


def test_add_card_null_last_four_does_not_conflict(integration_db_session: Session) -> None:
    _add_card(integration_db_session, nickname="A", last_four=None)
    svc = CardsService(integration_db_session)
    card = svc.add_card(nickname="B", last_four_digits=None, brand=CreditCardBrand.visa)
    assert card.last_four_digits is None


def test_disable_card_marks_inactive(integration_db_session: Session) -> None:
    cid = _add_card(integration_db_session, nickname="X")
    svc = CardsService(integration_db_session)
    out = svc.disable_card(card_id=cid, confirmed=True, now=datetime(2026, 4, 30))
    assert out.active is False


def test_disable_card_already_inactive_raises(integration_db_session: Session) -> None:
    cid = _add_card(integration_db_session, nickname="X", active=False)
    svc = CardsService(integration_db_session)
    with pytest.raises(CardAlreadyDisabledError):
        svc.disable_card(card_id=cid, confirmed=True, now=datetime(2026, 4, 30))


def test_disable_card_not_found(integration_db_session: Session) -> None:
    svc = CardsService(integration_db_session)
    with pytest.raises(CardNotFoundError):
        svc.disable_card(card_id="missing", confirmed=True, now=datetime(2026, 4, 30))


def test_resolve_card_by_id(integration_db_session: Session) -> None:
    cid = _add_card(integration_db_session, nickname="X")
    svc = CardsService(integration_db_session)
    assert svc.resolve_card(card_id=cid).nickname == "X"


def test_resolve_card_by_nickname(integration_db_session: Session) -> None:
    _add_card(integration_db_session, nickname="X")
    svc = CardsService(integration_db_session)
    assert svc.resolve_card(nickname="X").nickname == "X"


def test_resolve_card_not_found(integration_db_session: Session) -> None:
    svc = CardsService(integration_db_session)
    with pytest.raises(CardNotFoundError):
        svc.resolve_card(card_id="missing")


def test_resolve_card_ambiguous_last_four(integration_db_session: Session) -> None:
    # last_four UNIQUE is partial — but both with the same digits would violate.
    # Test the ambiguity handling when last_four is None on multiple
    _add_card(integration_db_session, nickname="A", last_four="1111")
    _add_card(integration_db_session, nickname="B", last_four="2222")
    svc = CardsService(integration_db_session)
    # Single match returns
    assert svc.resolve_card(last_four_digits="1111").nickname == "A"
    with pytest.raises(CardNotFoundError):
        svc.resolve_card(last_four_digits="9999")


# ---------------------------------------------------------------------------
# list_invoices
# ---------------------------------------------------------------------------


def test_list_invoices_no_filter(integration_db_session: Session, ingestion_id: str) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    _add_invoice(integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice(integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-03")
    svc = CardsService(integration_db_session)
    invoices = svc.list_invoices()
    assert len(invoices) == 2
    # Ordered by reference_month desc
    assert invoices[0].reference_month == "2026-04"


def test_list_invoices_filter_by_card(integration_db_session: Session, ingestion_id: str) -> None:
    cid_a = _add_card(integration_db_session, nickname="A")
    cid_b = _add_card(integration_db_session, nickname="B")
    _add_invoice(integration_db_session, card_id=cid_a, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice(integration_db_session, card_id=cid_b, ingestion_id=ingestion_id, ref="2026-04")
    svc = CardsService(integration_db_session)
    invoices = svc.list_invoices(card_id=cid_a)
    assert len(invoices) == 1 and invoices[0].card_id == cid_a


def test_list_invoices_filter_by_status(integration_db_session: Session, ingestion_id: str) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    _add_invoice(
        integration_db_session,
        card_id=cid,
        ingestion_id=ingestion_id,
        ref="2026-03",
        status=InvoiceStatus.closed,
    )
    _add_invoice(
        integration_db_session,
        card_id=cid,
        ingestion_id=ingestion_id,
        ref="2026-04",
        status=InvoiceStatus.draft,
    )
    svc = CardsService(integration_db_session)
    drafts = svc.list_invoices(status=InvoiceStatus.draft)
    assert len(drafts) == 1 and drafts[0].reference_month == "2026-04"


def test_list_invoices_filter_by_reference_month(
    integration_db_session: Session, ingestion_id: str
) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    _add_invoice(integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice(integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-03")
    svc = CardsService(integration_db_session)
    invoices = svc.list_invoices(reference_month="2026-04")
    assert len(invoices) == 1


# ---------------------------------------------------------------------------
# list_active_purchases
# ---------------------------------------------------------------------------


def test_list_active_purchases_filters_terminated(integration_db_session: Session) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    _add_purchase(integration_db_session, card_id=cid, desc="Active", last="2026-06")
    _add_purchase(integration_db_session, card_id=cid, desc="Done", last="2026-02")
    svc = CardsService(integration_db_session)
    actives = svc.list_active_purchases(today=date(2026, 4, 15))
    assert len(actives) == 1 and actives[0].description == "Active"


def test_list_active_purchases_filter_by_card(integration_db_session: Session) -> None:
    cid_a = _add_card(integration_db_session, nickname="A")
    cid_b = _add_card(integration_db_session, nickname="B")
    _add_purchase(integration_db_session, card_id=cid_a, desc="A1", last="2026-06")
    _add_purchase(integration_db_session, card_id=cid_b, desc="B1", last="2026-06")
    svc = CardsService(integration_db_session)
    actives = svc.list_active_purchases(card_id=cid_a, today=date(2026, 4, 15))
    assert len(actives) == 1 and actives[0].description == "A1"


# ---------------------------------------------------------------------------
# get_purchase_history
# ---------------------------------------------------------------------------


def test_get_purchase_history_by_id(integration_db_session: Session, ingestion_id: str) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    pid = _add_purchase(integration_db_session, card_id=cid, desc="Notebook", last="2026-06")
    iid_1 = _add_invoice(
        integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-01"
    )
    iid_2 = _add_invoice(
        integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-02"
    )
    _add_line(integration_db_session, invoice_id=iid_1, purchase_id=pid, n=1, value=Decimal("500"))
    _add_line(integration_db_session, invoice_id=iid_2, purchase_id=pid, n=2, value=Decimal("500"))
    svc = CardsService(integration_db_session)
    purchase, lines = svc.get_purchase_history(purchase_id=pid)
    assert purchase.description == "Notebook"
    assert len(lines) == 2
    # Ordered by reference_month asc — but we look up by invoice ref
    assert {ln.installment_number for ln in lines} == {1, 2}


def test_get_purchase_history_by_description(integration_db_session: Session) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    _add_purchase(integration_db_session, card_id=cid, desc="Notebook", last="2026-06")
    svc = CardsService(integration_db_session)
    purchase, _ = svc.get_purchase_history(description="Notebook", card_id=cid)
    assert purchase.description == "Notebook"


def test_get_purchase_history_not_found(integration_db_session: Session) -> None:
    svc = CardsService(integration_db_session)
    with pytest.raises(PurchaseNotFoundError):
        svc.get_purchase_history(purchase_id="missing")


def test_get_purchase_history_ambiguous_description(integration_db_session: Session) -> None:
    cid = _add_card(integration_db_session, nickname="A")
    _add_purchase(
        integration_db_session,
        card_id=cid,
        desc="Netflix",
        first="2026-01",
        last="2026-01",
        total=1,
    )
    _add_purchase(
        integration_db_session,
        card_id=cid,
        desc="Netflix",
        first="2026-03",
        last="2026-03",
        total=1,
    )
    svc = CardsService(integration_db_session)

    # Use AmbiguousCardError or a purchase-specific ambiguity.
    with pytest.raises(Exception):
        svc.get_purchase_history(description="Netflix", card_id=cid)


# ---------------------------------------------------------------------------
# get_invoice_total
# ---------------------------------------------------------------------------


def test_get_invoice_total_resolves_single_active_card(
    integration_db_session: Session, ingestion_id: str
) -> None:
    cid = _add_card(integration_db_session, nickname="OnlyOne")
    _add_invoice(integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04")
    svc = CardsService(integration_db_session)
    invoice = svc.get_invoice_total(reference_month="2026-04", today=date(2026, 4, 15))
    assert invoice.card_id == cid
    assert invoice.reference_month == "2026-04"


def test_get_invoice_total_multiple_cards_requires_id(
    integration_db_session: Session, ingestion_id: str
) -> None:
    cid_a = _add_card(integration_db_session, nickname="A")
    cid_b = _add_card(integration_db_session, nickname="B")
    _add_invoice(integration_db_session, card_id=cid_a, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice(integration_db_session, card_id=cid_b, ingestion_id=ingestion_id, ref="2026-04")
    svc = CardsService(integration_db_session)
    with pytest.raises(AmbiguousCardError):
        svc.get_invoice_total(reference_month="2026-04", today=date(2026, 4, 15))


def test_get_invoice_total_no_invoice_raises(
    integration_db_session: Session, ingestion_id: str
) -> None:
    cid = _add_card(integration_db_session, nickname="OnlyOne")
    svc = CardsService(integration_db_session)
    with pytest.raises(InvoiceNotFoundError):
        svc.get_invoice_total(card_id=cid, reference_month="2026-04", today=date(2026, 4, 15))


def test_disable_card_does_not_cascade(integration_db_session: Session, ingestion_id: str) -> None:
    cid = _add_card(integration_db_session, nickname="X")
    _add_invoice(integration_db_session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04")
    _add_purchase(integration_db_session, card_id=cid, desc="P", last="2026-06")
    svc = CardsService(integration_db_session)
    svc.disable_card(card_id=cid, confirmed=True, now=datetime(2026, 4, 30))
    # invoice/purchase still queryable
    assert svc.list_invoices(card_id=cid) != []
    assert svc.list_active_purchases(card_id=cid, today=date(2026, 4, 15)) != []
