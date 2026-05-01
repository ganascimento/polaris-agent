"""Integration tests for polaris.tools.cards handlers (feature 35)."""

from datetime import UTC, date
from decimal import Decimal
from uuid import uuid4

import pytest

from polaris.db.enums import CreditCardBrand, IngestionStatus, InvoiceStatus
from polaris.db.models.credit_card import CreditCardModel
from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.db.models.credit_card_purchase import CreditCardPurchaseModel
from polaris.db.models.ingestion_log import IngestionLogModel
from polaris.tools._schemas.cards import (
    AddCardInput,
    DisableCardInput,
    GetInvoiceTotalInput,
    GetPurchaseHistoryInput,
    ListCardsInput,
    ListInvoicesInput,
    ListPurchasesActiveInput,
)
from polaris.tools.cards import (
    _add_card,
    _disable_card,
    _get_invoice_total,
    _get_purchase_history,
    _list_cards,
    _list_invoices,
    _list_purchases_active,
)
from polaris.tools.envelope import ResultCode


def _new_id() -> str:
    return str(uuid4())


@pytest.fixture()
def populate_db(cli_db):
    engine, _ = cli_db
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        ing = IngestionLogModel(
            id=_new_id(),
            uploaded_file_ref="x",
            llm_model="m",
            raw_llm_response="",
            validation_status=IngestionStatus.ok,
        )
        session.add(ing)
        session.commit()
        yield session, ing.id


def _add_card_row(
    session, *, nickname: str, last_four: str | None = None, active: bool = True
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


def _add_invoice_row(
    session,
    *,
    card_id: str,
    ingestion_id: str,
    ref: str,
    status: InvoiceStatus = InvoiceStatus.draft,
    total: str = "1500.00",
) -> str:
    iid = _new_id()
    session.add(
        CreditCardInvoiceModel(
            id=iid,
            card_id=card_id,
            reference_month=ref,
            closing_date=date(2026, int(ref.split("-")[1]), 10),
            due_date=date(2026, int(ref.split("-")[1]), 20),
            total_value=Decimal(total),
            status=status,
            ingestion_id=ingestion_id,
        )
    )
    session.flush()
    return iid


def _add_purchase_row(
    session,
    *,
    card_id: str,
    desc: str,
    first: str = "2026-01",
    last: str = "2026-06",
    monthly: str = "500.00",
    total: int = 6,
) -> str:
    pid = _new_id()
    session.add(
        CreditCardPurchaseModel(
            id=pid,
            card_id=card_id,
            description=desc,
            purchase_date=date(2026, 1, 10),
            total_value=Decimal(monthly) * total,
            monthly_value=Decimal(monthly),
            installments_total=total,
            first_installment_month=first,
            last_installment_month=last,
        )
    )
    session.flush()
    return pid


# ---------------------------------------------------------------------------
# list_cards
# ---------------------------------------------------------------------------


def test_list_cards_excludes_inactive_by_default(populate_db) -> None:
    session, _ = populate_db
    _add_card_row(session, nickname="Active")
    _add_card_row(session, nickname="Inactive", active=False)
    session.commit()

    result = _list_cards(ListCardsInput())
    payload = result.to_dict()
    assert payload["ok"] is True
    nicknames = [c["nickname"] for c in payload["data"]["cards"]]
    assert "Active" in nicknames
    assert "Inactive" not in nicknames


def test_list_cards_include_inactive(populate_db) -> None:
    session, _ = populate_db
    _add_card_row(session, nickname="Active")
    _add_card_row(session, nickname="Inactive", active=False)
    session.commit()

    result = _list_cards(ListCardsInput(include_inactive=True))
    nicknames = {c["nickname"] for c in result.to_dict()["data"]["cards"]}
    assert nicknames == {"Active", "Inactive"}


# ---------------------------------------------------------------------------
# add_card
# ---------------------------------------------------------------------------


def test_add_card_creates(populate_db) -> None:
    populate_db  # touch
    result = _add_card(
        AddCardInput(nickname="Nubank", brand="visa", last_four_digits="1234", closing_day=10)
    )
    payload = result.to_dict()
    assert payload["ok"] is True
    assert payload["data"]["nickname"] == "Nubank"
    assert payload["data"]["last_four_digits"] == "1234"
    assert payload["data"]["closing_day"] == 10


def test_add_card_duplicate_nickname(populate_db) -> None:
    session, _ = populate_db
    _add_card_row(session, nickname="Nubank")
    session.commit()

    result = _add_card(AddCardInput(nickname="Nubank", brand="visa"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value
    assert "nickname" in d["error"]["message"].lower()


def test_add_card_duplicate_last_four(populate_db) -> None:
    session, _ = populate_db
    _add_card_row(session, nickname="A", last_four="1234")
    session.commit()

    result = _add_card(AddCardInput(nickname="B", brand="visa", last_four_digits="1234"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


# ---------------------------------------------------------------------------
# disable_card
# ---------------------------------------------------------------------------


def test_disable_card_requires_confirm(populate_db) -> None:
    session, _ = populate_db
    cid = _add_card_row(session, nickname="X")
    session.commit()

    result = _disable_card(DisableCardInput(card_id=cid, confirm=False))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.permission_denied.value


def test_disable_card_with_confirm(populate_db) -> None:
    session, _ = populate_db
    cid = _add_card_row(session, nickname="X")
    session.commit()

    result = _disable_card(DisableCardInput(card_id=cid, confirm=True))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["active"] is False


def test_disable_card_already_inactive(populate_db) -> None:
    session, _ = populate_db
    cid = _add_card_row(session, nickname="X", active=False)
    session.commit()

    result = _disable_card(DisableCardInput(card_id=cid, confirm=True))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


def test_disable_card_not_found(populate_db) -> None:
    populate_db
    result = _disable_card(DisableCardInput(card_id="missing", confirm=True))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.not_found.value


def test_disable_card_does_not_cascade(populate_db) -> None:
    session, ingestion_id = populate_db
    cid = _add_card_row(session, nickname="X")
    _add_invoice_row(session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04")
    _add_purchase_row(session, card_id=cid, desc="P", last="2026-06")
    session.commit()

    _disable_card(DisableCardInput(card_id=cid, confirm=True))

    # invoices and purchases remain accessible
    invoices = _list_invoices(ListInvoicesInput(card_id=cid))
    assert invoices.to_dict()["ok"] is True
    assert len(invoices.to_dict()["data"]["invoices"]) == 1


# ---------------------------------------------------------------------------
# list_invoices
# ---------------------------------------------------------------------------


def test_list_invoices_no_filter(populate_db) -> None:
    session, ingestion_id = populate_db
    cid = _add_card_row(session, nickname="A")
    _add_invoice_row(session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice_row(session, card_id=cid, ingestion_id=ingestion_id, ref="2026-03")
    session.commit()

    result = _list_invoices(ListInvoicesInput())
    invoices = result.to_dict()["data"]["invoices"]
    assert len(invoices) == 2
    # Ordered by reference_month desc
    assert invoices[0]["reference_month"] == "2026-04"


def test_list_invoices_filter_by_card(populate_db) -> None:
    session, ingestion_id = populate_db
    cid_a = _add_card_row(session, nickname="A")
    cid_b = _add_card_row(session, nickname="B")
    _add_invoice_row(session, card_id=cid_a, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice_row(session, card_id=cid_b, ingestion_id=ingestion_id, ref="2026-04")
    session.commit()

    result = _list_invoices(ListInvoicesInput(card_id=cid_a))
    invoices = result.to_dict()["data"]["invoices"]
    assert len(invoices) == 1


def test_list_invoices_filter_by_status(populate_db) -> None:
    session, ingestion_id = populate_db
    cid = _add_card_row(session, nickname="A")
    _add_invoice_row(
        session, card_id=cid, ingestion_id=ingestion_id, ref="2026-03", status=InvoiceStatus.closed
    )
    _add_invoice_row(
        session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04", status=InvoiceStatus.draft
    )
    session.commit()

    result = _list_invoices(ListInvoicesInput(status="draft"))
    invoices = result.to_dict()["data"]["invoices"]
    assert len(invoices) == 1
    assert invoices[0]["reference_month"] == "2026-04"


# ---------------------------------------------------------------------------
# list_purchases_active
# ---------------------------------------------------------------------------


def test_list_purchases_active_filters_terminated(populate_db) -> None:
    session, _ = populate_db
    cid = _add_card_row(session, nickname="A")
    _add_purchase_row(session, card_id=cid, desc="Active", last="2099-12")
    _add_purchase_row(session, card_id=cid, desc="Done", last="2020-01")
    session.commit()

    result = _list_purchases_active(ListPurchasesActiveInput())
    payload = result.to_dict()["data"]
    descs = [p["description"] for p in payload["purchases"]]
    assert "Active" in descs
    assert "Done" not in descs


def test_list_purchases_active_remaining_calculation(populate_db) -> None:
    from datetime import datetime as _dt

    session, _ = populate_db
    cid = _add_card_row(session, nickname="A")
    now_month = _dt.now(UTC).strftime("%Y-%m")
    yr, mo = now_month.split("-")
    # last = current + 12 months → 13 months inclusive
    last_yr = str(int(yr) + 1)
    _add_purchase_row(
        session,
        card_id=cid,
        desc="Long",
        first=now_month,
        last=f"{last_yr}-{mo}",
        total=13,
    )
    session.commit()

    result = _list_purchases_active(ListPurchasesActiveInput())
    p = result.to_dict()["data"]["purchases"][0]
    assert p["installments_remaining"] == 13
    assert p["installments_paid"] == 0
    assert p["installments_paid"] + p["installments_remaining"] == p["installments_total"]


# ---------------------------------------------------------------------------
# get_purchase_history
# ---------------------------------------------------------------------------


def test_get_purchase_history_by_id(populate_db) -> None:
    session, ingestion_id = populate_db
    cid = _add_card_row(session, nickname="A")
    pid = _add_purchase_row(session, card_id=cid, desc="Notebook", last="2026-06")
    iid = _add_invoice_row(session, card_id=cid, ingestion_id=ingestion_id, ref="2026-01")
    session.add(
        CreditCardInvoiceLineModel(
            id=_new_id(),
            invoice_id=iid,
            purchase_id=pid,
            installment_number=1,
            value=Decimal("500"),
            raw_description="L1",
        )
    )
    session.commit()

    result = _get_purchase_history(GetPurchaseHistoryInput(purchase_id=pid))
    d = result.to_dict()["data"]
    assert d["purchase"]["description"] == "Notebook"
    assert len(d["lines"]) == 1


def test_get_purchase_history_by_description(populate_db) -> None:
    session, _ = populate_db
    cid = _add_card_row(session, nickname="A")
    _add_purchase_row(session, card_id=cid, desc="Notebook", last="2026-06")
    session.commit()

    result = _get_purchase_history(GetPurchaseHistoryInput(description="Notebook", card_id=cid))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["purchase"]["description"] == "Notebook"


def test_get_purchase_history_not_found(populate_db) -> None:
    populate_db
    result = _get_purchase_history(GetPurchaseHistoryInput(purchase_id="missing"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.not_found.value


# ---------------------------------------------------------------------------
# get_invoice_total
# ---------------------------------------------------------------------------


def test_get_invoice_total_single_card_no_id(populate_db) -> None:
    session, ingestion_id = populate_db
    cid = _add_card_row(session, nickname="OnlyOne")
    _add_invoice_row(
        session, card_id=cid, ingestion_id=ingestion_id, ref="2026-04", total="2500.00"
    )
    session.commit()

    result = _get_invoice_total(GetInvoiceTotalInput(reference_month="2026-04"))
    d = result.to_dict()
    assert d["ok"] is True
    assert d["data"]["total_value"] == "2500.00"
    assert d["data"]["card_nickname"] == "OnlyOne"


def test_get_invoice_total_multiple_cards_requires_id(populate_db) -> None:
    session, ingestion_id = populate_db
    cid_a = _add_card_row(session, nickname="A")
    cid_b = _add_card_row(session, nickname="B")
    _add_invoice_row(session, card_id=cid_a, ingestion_id=ingestion_id, ref="2026-04")
    _add_invoice_row(session, card_id=cid_b, ingestion_id=ingestion_id, ref="2026-04")
    session.commit()

    result = _get_invoice_total(GetInvoiceTotalInput(reference_month="2026-04"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.invalid_args.value


def test_get_invoice_total_no_invoice(populate_db) -> None:
    session, _ = populate_db
    cid = _add_card_row(session, nickname="OnlyOne")
    session.commit()

    result = _get_invoice_total(GetInvoiceTotalInput(card_id=cid, reference_month="2026-04"))
    d = result.to_dict()
    assert d["ok"] is False
    assert d["error"]["code"] == ResultCode.not_found.value
