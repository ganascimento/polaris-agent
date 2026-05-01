"""Unit tests for Pydantic input schemas in polaris/tools/_schemas/cards.py."""

import pytest
from pydantic import ValidationError

from polaris.tools._schemas.cards import (
    AddCardInput,
    DisableCardInput,
    GetInvoiceTotalInput,
    GetPurchaseHistoryInput,
    ListCardsInput,
    ListInvoicesInput,
    ListPurchasesActiveInput,
)


class TestListCardsInput:
    def test_default_excludes_inactive(self) -> None:
        x = ListCardsInput()
        assert x.include_inactive is False

    def test_extra_forbidden(self) -> None:
        with pytest.raises(ValidationError):
            ListCardsInput(unknown_arg=True)


class TestAddCardInput:
    def test_minimum_valid(self) -> None:
        x = AddCardInput(nickname="Nubank", brand="visa")
        assert x.last_four_digits is None
        assert x.closing_day is None

    def test_last_four_pattern(self) -> None:
        AddCardInput(nickname="Nubank", brand="visa", last_four_digits="1234")
        with pytest.raises(ValidationError):
            AddCardInput(nickname="Nubank", brand="visa", last_four_digits="12")
        with pytest.raises(ValidationError):
            AddCardInput(nickname="Nubank", brand="visa", last_four_digits="abcd")

    def test_brand_literal(self) -> None:
        with pytest.raises(ValidationError):
            AddCardInput(nickname="Nubank", brand="invalid")

    def test_closing_day_bounds(self) -> None:
        AddCardInput(nickname="Nubank", brand="visa", closing_day=15)
        with pytest.raises(ValidationError):
            AddCardInput(nickname="Nubank", brand="visa", closing_day=0)
        with pytest.raises(ValidationError):
            AddCardInput(nickname="Nubank", brand="visa", closing_day=32)

    def test_nickname_required(self) -> None:
        with pytest.raises(ValidationError):
            AddCardInput(nickname="", brand="visa")


class TestDisableCardInput:
    def test_requires_one_identifier(self) -> None:
        with pytest.raises(ValidationError):
            DisableCardInput()
        with pytest.raises(ValidationError):
            DisableCardInput(card_id="x", nickname="y")

    def test_default_confirm_false(self) -> None:
        x = DisableCardInput(card_id="x")
        assert x.confirm is False


class TestListInvoicesInput:
    def test_no_args(self) -> None:
        x = ListInvoicesInput()
        assert x.card_id is None and x.reference_month is None and x.status is None

    def test_reference_month_format(self) -> None:
        ListInvoicesInput(reference_month="2026-04")
        with pytest.raises(ValidationError):
            ListInvoicesInput(reference_month="2026-13")

    def test_status_literal(self) -> None:
        ListInvoicesInput(status="draft")
        ListInvoicesInput(status="closed")
        with pytest.raises(ValidationError):
            ListInvoicesInput(status="bogus")

    def test_card_id_and_nickname_conflict(self) -> None:
        with pytest.raises(ValidationError):
            ListInvoicesInput(card_id="x", nickname="y")


class TestListPurchasesActiveInput:
    def test_default(self) -> None:
        x = ListPurchasesActiveInput()
        assert x.card_id is None and x.nickname is None

    def test_card_id_and_nickname_conflict(self) -> None:
        with pytest.raises(ValidationError):
            ListPurchasesActiveInput(card_id="x", nickname="y")


class TestGetPurchaseHistoryInput:
    def test_purchase_id_alone(self) -> None:
        GetPurchaseHistoryInput(purchase_id="p1")

    def test_description_with_card(self) -> None:
        GetPurchaseHistoryInput(description="Notebook", card_id="c1")
        GetPurchaseHistoryInput(description="Notebook", nickname="Nubank")

    def test_description_without_card_rejected(self) -> None:
        with pytest.raises(ValidationError):
            GetPurchaseHistoryInput(description="Notebook")

    def test_neither_rejected(self) -> None:
        with pytest.raises(ValidationError):
            GetPurchaseHistoryInput()


class TestGetInvoiceTotalInput:
    def test_default(self) -> None:
        x = GetInvoiceTotalInput()
        assert x.card_id is None and x.nickname is None and x.reference_month is None

    def test_reference_month(self) -> None:
        GetInvoiceTotalInput(reference_month="2026-04")
        with pytest.raises(ValidationError):
            GetInvoiceTotalInput(reference_month="2026-13")

    def test_card_id_and_nickname_conflict(self) -> None:
        with pytest.raises(ValidationError):
            GetInvoiceTotalInput(card_id="x", nickname="y")
