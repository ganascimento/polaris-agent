from datetime import UTC, date, datetime
from decimal import Decimal

from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
from polaris.expenses.domain.services.statement_matcher import (
    MatcherParsedTransaction,
    plan_statement,
)


def _parsed(
    description: str,
    *,
    value: Decimal,
    occurred_at: datetime | None = None,
    external_id: str | None = None,
    pending: bool = False,
) -> MatcherParsedTransaction:
    return MatcherParsedTransaction(
        occurred_at=occurred_at or datetime(2026, 4, 28, 10, 0, tzinfo=UTC),
        value=value,
        description=description,
        raw_description=description,
        external_id=external_id,
        pending=pending,
    )


def _existing(
    description: str,
    *,
    value: Decimal,
    occurred_at: datetime,
    external_id: str | None = None,
    tx_id: str = "tx-existing",
) -> BankTransaction:
    return BankTransaction(
        id=tx_id,
        occurred_at=occurred_at,
        value=value,
        description=description,
        raw_description=description,
        category="other",
        external_id=external_id,
        entry_id=None,
        ingestion_id="ing-1",
    )


def _entry(
    description: str,
    *,
    value: Decimal,
    due_date: date,
    entry_id: str = "entry-1",
) -> FixedExpenseEntry:
    return FixedExpenseEntry(
        id=entry_id,
        template_id=None,
        reference_month=due_date.strftime("%Y-%m"),
        description=description,
        category="other",
        due_date=due_date,
        value=value,
        paid=False,
        paid_at=None,
    )


class FakeEmbedder:
    def __init__(self, mapping: dict[str, list[float]]) -> None:
        self.mapping = mapping

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self.mapping[t] for t in texts]


# ── dedup ────────────────────────────────────────────────────────────────


def test_duplicate_via_external_id():
    moment = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    parsed = _parsed("Cinema", value=Decimal("-50"), occurred_at=moment, external_id="X1")
    existing = _existing("Cinema", value=Decimal("-50"), occurred_at=moment, external_id="X1")
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[existing],
        open_entries=[],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "duplicate"


def test_duplicate_via_natural_key():
    moment = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    parsed = _parsed("Cinema", value=Decimal("-50"), occurred_at=moment)
    existing = _existing("cinema", value=Decimal("-50"), occurred_at=moment)
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[existing],
        open_entries=[],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "duplicate"


def test_update_pending_via_external_id():
    moment = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    parsed = _parsed(
        "Cinema HD", value=Decimal("-55"), occurred_at=moment, external_id="X1"
    )
    existing = _existing(
        "Cinema", value=Decimal("-50"), occurred_at=moment, external_id="X1"
    )
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[existing],
        open_entries=[],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "update_pending"
    assert decisions[0].existing_tx is existing


def test_new_transaction_when_no_existing():
    parsed = _parsed("Cinema", value=Decimal("-50"))
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].action == "new_transaction"


# ── match-to-entry ───────────────────────────────────────────────────────


def test_match_to_entry_when_unique_candidate():
    moment = datetime(2026, 4, 27, 14, 0, tzinfo=UTC)
    parsed = _parsed("Aluguel", value=Decimal("-1800"), occurred_at=moment)
    entry = _entry("Aluguel", value=Decimal("1800"), due_date=date(2026, 4, 28))
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[entry],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].entry_match is entry
    assert decisions[0].action == "new_transaction"


def test_no_match_when_value_mismatch():
    parsed = _parsed(
        "Aluguel",
        value=Decimal("-2000"),
        occurred_at=datetime(2026, 4, 27, tzinfo=UTC),
    )
    entry = _entry("Aluguel", value=Decimal("1800"), due_date=date(2026, 4, 28))
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[entry],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].entry_match is None


def test_no_match_when_outside_day_window():
    parsed = _parsed(
        "Aluguel",
        value=Decimal("-1800"),
        occurred_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    entry = _entry("Aluguel", value=Decimal("1800"), due_date=date(2026, 4, 28))
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[entry],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].entry_match is None


def test_ambiguous_when_two_candidates_close_in_sim():
    moment = datetime(2026, 4, 27, 14, 0, tzinfo=UTC)
    parsed = _parsed("Mensalidade", value=Decimal("-300"), occurred_at=moment)
    entry_a = _entry(
        "Mensalidade academia", value=Decimal("300"), due_date=date(2026, 4, 28), entry_id="e-a"
    )
    entry_b = _entry(
        "Mensalidade clube", value=Decimal("300"), due_date=date(2026, 4, 28), entry_id="e-b"
    )
    embedder = FakeEmbedder(
        {
            "Mensalidade": [1.0, 0.0],
            "Mensalidade academia": [0.6, 0.8],
            "Mensalidade clube": [0.58, 0.81],
        }
    )
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[entry_a, entry_b],
        embedder=embedder,
    )
    assert decisions[0].action == "ambiguous_match"
    assert {e.id for e in decisions[0].entry_candidates} == {"e-a", "e-b"}


def test_inflow_does_not_match_entry():
    parsed = _parsed(
        "Receita",
        value=Decimal("1800"),
        occurred_at=datetime(2026, 4, 28, tzinfo=UTC),
    )
    entry = _entry("Aluguel", value=Decimal("1800"), due_date=date(2026, 4, 28))
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[entry],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].entry_match is None
    assert decisions[0].action == "new_transaction"


def test_each_entry_matched_at_most_once():
    moment = datetime(2026, 4, 27, 14, 0, tzinfo=UTC)
    parsed_a = _parsed("Aluguel", value=Decimal("-1800"), occurred_at=moment)
    parsed_b = _parsed("Aluguel", value=Decimal("-1800"), occurred_at=moment)
    entry = _entry("Aluguel", value=Decimal("1800"), due_date=date(2026, 4, 28))
    decisions = plan_statement(
        parsed=[parsed_a, parsed_b],
        existing_transactions=[],
        open_entries=[entry],
        embedder=FakeEmbedder({}),
    )
    matches = [d for d in decisions if d.entry_match is not None]
    assert len(matches) == 1


def test_outflow_value_sign_normalization():
    """`parsed.value=-1800` matches `entry.value=1800` (matcher uses `abs`)."""
    parsed = _parsed(
        "Aluguel", value=Decimal("-1800"), occurred_at=datetime(2026, 4, 27, tzinfo=UTC)
    )
    entry = _entry("Aluguel", value=Decimal("1800"), due_date=date(2026, 4, 28))
    decisions = plan_statement(
        parsed=[parsed],
        existing_transactions=[],
        open_entries=[entry],
        embedder=FakeEmbedder({}),
    )
    assert decisions[0].entry_match is entry
