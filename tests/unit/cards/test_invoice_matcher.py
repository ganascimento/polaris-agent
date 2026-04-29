from datetime import date
from decimal import Decimal

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.services.invoice_matcher import (
    MatcherParsedLine,
    _shift_year_month,
    match_invoice_lines,
)


def _purchase(
    description: str,
    *,
    card_id: str = "card-1",
    installments_total: int = 12,
    first_installment_month: str = "2026-01",
    last_installment_month: str = "2026-12",
) -> CreditCardPurchase:
    return CreditCardPurchase(
        id=description,
        card_id=card_id,
        description=description,
        purchase_date=date(2026, 1, 1),
        total_value=Decimal("1200"),
        monthly_value=Decimal("100"),
        installments_total=installments_total,
        first_installment_month=first_installment_month,
        last_installment_month=last_installment_month,
        subscription_subcategory=None,
    )


def _line(
    description: str,
    *,
    value: Decimal = Decimal("100"),
    installment_current: int = 1,
    installments_total: int = 12,
    last_installment_month: str = "2026-12",
) -> MatcherParsedLine:
    return MatcherParsedLine(
        description=description,
        value=value,
        installment_current=installment_current,
        installments_total=installments_total,
        last_installment_month=last_installment_month,
        raw_description=description,
    )


class FakeEmbedder:
    def __init__(self, mapping: dict[str, list[float]]) -> None:
        self.mapping = mapping

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            if t not in self.mapping:
                raise KeyError(f"FakeEmbedder has no vector for {t!r}")
            out.append(self.mapping[t])
        return out


# ── _shift_year_month ────────────────────────────────────────────────────


def test_shift_year_month_zero_offset():
    assert _shift_year_month("2026-05", 0) == "2026-05"


def test_shift_year_month_within_year():
    assert _shift_year_month("2026-05", 2) == "2026-03"


def test_shift_year_month_crosses_year_backwards():
    assert _shift_year_month("2026-02", 5) == "2025-09"


# ── matcher decisions ────────────────────────────────────────────────────


def test_create_when_no_existing_purchase():
    decisions = match_invoice_lines(
        parsed_lines=[_line("iPhone")],
        reference_month="2026-05",
        card_id="card-1",
        existing_purchases=[],
        embedder=FakeEmbedder({}),
    )
    assert len(decisions) == 1
    assert decisions[0].action == "create_purchase"
    assert decisions[0].first_installment_month == "2026-05"


def test_match_purchase_via_exact():
    purchase = _purchase("iPhone")
    decisions = match_invoice_lines(
        parsed_lines=[
            _line(
                "iPhone",
                installment_current=3,
                installments_total=12,
                last_installment_month="2026-12",
            )
        ],
        reference_month="2026-03",
        card_id="card-1",
        existing_purchases=[purchase],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "match_purchase"
    assert decisions[0].existing_purchase is purchase
    assert decisions[0].first_installment_month == "2026-01"


def test_match_purchase_via_fuzzy():
    purchase = _purchase("iPhone")
    embedder = FakeEmbedder(
        {"iphone novo": [1.0, 0.0], "iPhone": [0.95, 0.31]}
    )
    decisions = match_invoice_lines(
        parsed_lines=[
            _line(
                "iphone novo",
                installments_total=12,
                installment_current=1,
                last_installment_month="2026-12",
            )
        ],
        reference_month="2026-01",
        card_id="card-1",
        existing_purchases=[purchase],
        embedder=embedder,
    )
    assert decisions[0].action == "match_purchase"
    assert decisions[0].existing_purchase is purchase


def test_ambiguous_when_two_purchases_close():
    purchase_a = _purchase("Mac mini m2")
    purchase_b = _purchase("Mac studio m2")
    embedder = FakeEmbedder(
        {
            "Mac": [1.0, 0.0],
            "Mac mini m2": [0.78, 0.6258],
            "Mac studio m2": [0.76, 0.6499],
        }
    )
    decisions = match_invoice_lines(
        parsed_lines=[_line("Mac", installment_current=1, last_installment_month="2026-12")],
        reference_month="2026-01",
        card_id="card-1",
        existing_purchases=[purchase_a, purchase_b],
        embedder=embedder,
    )
    assert decisions[0].action == "ambiguous"
    assert {p.description for p in decisions[0].candidates} == {
        "Mac mini m2",
        "Mac studio m2",
    }


def test_filters_by_card_id():
    other_card = _purchase("iPhone", card_id="card-2")
    decisions = match_invoice_lines(
        parsed_lines=[_line("iPhone", installment_current=1, last_installment_month="2026-12")],
        reference_month="2026-01",
        card_id="card-1",
        existing_purchases=[other_card],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "create_purchase"


def test_filters_by_installments_total():
    different_installments = _purchase(
        "iPhone", installments_total=6, last_installment_month="2026-06"
    )
    decisions = match_invoice_lines(
        parsed_lines=[
            _line(
                "iPhone",
                installments_total=12,
                installment_current=1,
                last_installment_month="2026-12",
            )
        ],
        reference_month="2026-01",
        card_id="card-1",
        existing_purchases=[different_installments],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "create_purchase"


def test_first_installment_month_calculation_within_year():
    # ref 2026-05, current 3 → first 2026-03
    decisions = match_invoice_lines(
        parsed_lines=[
            _line(
                "X",
                installment_current=3,
                installments_total=4,
                last_installment_month="2026-06",
            )
        ],
        reference_month="2026-05",
        card_id="card-1",
        existing_purchases=[],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].first_installment_month == "2026-03"


def test_at_sight_purchase_first_equals_last():
    decisions = match_invoice_lines(
        parsed_lines=[
            _line(
                "Coffee",
                installment_current=1,
                installments_total=1,
                last_installment_month="2026-05",
            )
        ],
        reference_month="2026-05",
        card_id="card-1",
        existing_purchases=[],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].first_installment_month == "2026-05"


def test_create_when_only_candidate_below_ambiguous_threshold():
    purchase = _purchase("Aluguel")
    embedder = FakeEmbedder({"Cinema": [1.0, 0.0], "Aluguel": [0.0, 1.0]})
    decisions = match_invoice_lines(
        parsed_lines=[_line("Cinema", installment_current=1, last_installment_month="2026-12")],
        reference_month="2026-01",
        card_id="card-1",
        existing_purchases=[purchase],
        embedder=embedder,
    )
    assert decisions[0].action == "create_purchase"
