from datetime import date
from decimal import Decimal

import pytest

from polaris.cards.domain.exceptions import (
    InvoiceAlreadyClosedError,
    InvoiceNotReadyToCloseError,
)
from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.db.enums import InvoiceStatus


def _line(value: Decimal, line_id: str = "L") -> InvoiceLine:
    return InvoiceLine(
        id=line_id,
        invoice_id="inv-1",
        purchase_id="P",
        installment_number=1,
        value=value,
        raw_description="x",
    )


def _draft_invoice(**overrides) -> Invoice:
    base = dict(
        id="inv-1",
        card_id="card-1",
        reference_month="2026-04",
        closing_date=date(2026, 4, 25),
        due_date=date(2026, 5, 5),
        total_value=Decimal("0"),
        status=InvoiceStatus.draft,
        ingestion_id="ing-1",
        lines=[],
    )
    base.update(overrides)
    return Invoice(**base)


# ── close ────────────────────────────────────────────────────────────────


def test_close_flips_status_and_sums_lines():
    invoice = _draft_invoice(
        lines=[
            _line(Decimal("100.00"), "L1"),
            _line(Decimal("250.50"), "L2"),
        ]
    )
    invoice.close(date(2026, 4, 25))
    assert invoice.status == InvoiceStatus.closed
    assert invoice.total_value == Decimal("350.50")


def test_close_with_no_lines_zeroes_total():
    invoice = _draft_invoice(total_value=Decimal("999.00"), lines=[])
    invoice.close(date(2026, 4, 25))
    assert invoice.status == InvoiceStatus.closed
    assert invoice.total_value == Decimal("0")


def test_close_after_closing_date_works():
    invoice = _draft_invoice(closing_date=date(2026, 4, 25))
    invoice.close(date(2026, 4, 28))
    assert invoice.status == InvoiceStatus.closed


def test_close_before_closing_date_raises():
    invoice = _draft_invoice(closing_date=date(2026, 4, 25))
    with pytest.raises(InvoiceNotReadyToCloseError) as exc_info:
        invoice.close(date(2026, 4, 20))
    assert exc_info.value.invoice_id == "inv-1"
    assert invoice.status == InvoiceStatus.draft  # not mutated on failure


def test_close_already_closed_raises():
    invoice = _draft_invoice(status=InvoiceStatus.closed)
    with pytest.raises(InvoiceAlreadyClosedError) as exc_info:
        invoice.close(date(2026, 4, 25))
    assert exc_info.value.invoice_id == "inv-1"


# ── is_overdue ───────────────────────────────────────────────────────────


def test_is_overdue_when_closed_and_past_due_date():
    invoice = _draft_invoice(status=InvoiceStatus.closed, due_date=date(2026, 5, 5))
    assert invoice.is_overdue(date(2026, 5, 6)) is True


def test_is_overdue_false_when_draft():
    invoice = _draft_invoice(status=InvoiceStatus.draft, due_date=date(2026, 5, 5))
    assert invoice.is_overdue(date(2026, 5, 30)) is False


def test_is_overdue_false_when_closed_and_not_past_due():
    invoice = _draft_invoice(status=InvoiceStatus.closed, due_date=date(2026, 5, 5))
    assert invoice.is_overdue(date(2026, 5, 5)) is False
    assert invoice.is_overdue(date(2026, 5, 4)) is False


# ── can_accept_purchase ──────────────────────────────────────────────────


def test_can_accept_purchase_when_draft():
    invoice = _draft_invoice(status=InvoiceStatus.draft)
    assert invoice.can_accept_purchase() is True


def test_cannot_accept_purchase_when_closed():
    invoice = _draft_invoice(status=InvoiceStatus.closed)
    assert invoice.can_accept_purchase() is False
