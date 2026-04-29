from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.expenses.repository import (
    FixedExpenseEntryRepository,
)
from polaris.expenses.service import ExpensesService
from polaris.ingestion.parsers.statement import (
    ParsedTransaction,
    StatementParseResult,
)


class FixedEmbedder:
    """Embedder where unrelated descriptions are orthogonal."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def _vec(self, text: str) -> list[float]:
        h = abs(hash(text))
        vec = [0.0] * 64
        vec[h % 64] = 1.0
        return vec


def _parsed(
    description: str,
    *,
    value: Decimal,
    occurred_at: datetime | None = None,
    external_id: str | None = None,
    pending: bool = False,
) -> ParsedTransaction:
    return ParsedTransaction(
        occurred_at=occurred_at or datetime(2026, 4, 28, 10, 0, tzinfo=UTC),
        value=value,
        description=description,
        raw_description=description,
        external_id=external_id,
        pending=pending,
    )


def _result(*txs: ParsedTransaction) -> StatementParseResult:
    return StatementParseResult(
        bank_name="Test Bank",
        transactions=list(txs),
        flagged=[],
        total_input_lines=len(txs),
    )


def _seed_entry(
    session: Session,
    *,
    description: str,
    value: Decimal,
    due_date: date,
    paid: bool = False,
) -> str:
    from uuid import uuid4

    eid = str(uuid4())
    session.add(
        FixedExpenseEntryModel(
            id=eid,
            template_id=None,
            reference_month=due_date.strftime("%Y-%m"),
            description=description,
            category="other",
            due_date=due_date,
            value=value,
            paid=paid,
        )
    )
    session.flush()
    return eid


@pytest.fixture()
def service(integration_db_session: Session) -> ExpensesService:
    return ExpensesService(integration_db_session, embedder=FixedEmbedder())


def test_creates_new_transactions(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    result = service.apply_statement_parse(
        _result(_parsed("Cinema", value=Decimal("-50"))),
        ingestion_id=ingestion_id,
    )
    assert len(result.created_transactions) == 1
    assert result.duplicates == 0


def test_skips_duplicates_silently(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    parse = _result(
        _parsed("Cinema", value=Decimal("-50"), external_id="X1"),
    )
    service.apply_statement_parse(parse, ingestion_id=ingestion_id)
    second = service.apply_statement_parse(parse, ingestion_id=ingestion_id)
    assert second.duplicates == 1
    assert second.created_transactions == []
    count = integration_db_session.scalar(
        select(func.count()).select_from(BankTransactionModel)
    )
    assert count == 1


def test_updates_pending_to_effective(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    moment = datetime(2026, 4, 28, 10, 0, tzinfo=UTC)
    service.apply_statement_parse(
        _result(
            _parsed(
                "Cinema",
                value=Decimal("-50"),
                external_id="X1",
                occurred_at=moment,
                pending=True,
            )
        ),
        ingestion_id=ingestion_id,
    )
    second = service.apply_statement_parse(
        _result(
            _parsed(
                "Cinema HD",
                value=Decimal("-55"),
                external_id="X1",
                occurred_at=moment,
                pending=False,
            )
        ),
        ingestion_id=ingestion_id,
    )
    assert len(second.updated_transactions) == 1
    assert second.created_transactions == []
    persisted = integration_db_session.scalar(
        select(BankTransactionModel).where(BankTransactionModel.external_id == "X1")
    )
    assert persisted.description == "Cinema HD"
    assert persisted.value == Decimal("-55")


def test_matches_outflow_to_open_entry(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    entry_id = _seed_entry(
        integration_db_session,
        description="Aluguel",
        value=Decimal("1800"),
        due_date=date(2026, 4, 28),
    )
    result = service.apply_statement_parse(
        _result(
            _parsed(
                "Aluguel",
                value=Decimal("-1800"),
                occurred_at=datetime(2026, 4, 27, 14, 0, tzinfo=UTC),
            )
        ),
        ingestion_id=ingestion_id,
    )
    assert len(result.entries_marked_paid) == 1
    persisted_entry = integration_db_session.get(FixedExpenseEntryModel, entry_id)
    assert persisted_entry.paid is True
    persisted_tx = integration_db_session.scalars(
        select(BankTransactionModel)
    ).one()
    assert persisted_tx.entry_id == entry_id


def test_does_not_match_inflow(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    entry_id = _seed_entry(
        integration_db_session,
        description="Aluguel",
        value=Decimal("1800"),
        due_date=date(2026, 4, 28),
    )
    result = service.apply_statement_parse(
        _result(
            _parsed(
                "Receita",
                value=Decimal("1800"),
                occurred_at=datetime(2026, 4, 28, tzinfo=UTC),
            )
        ),
        ingestion_id=ingestion_id,
    )
    assert result.entries_marked_paid == []
    persisted_entry = integration_db_session.get(FixedExpenseEntryModel, entry_id)
    assert persisted_entry.paid is False


def test_pending_question_when_ambiguous(
    integration_db_session: Session, ingestion_id: str
):
    moment = datetime(2026, 4, 27, 14, 0, tzinfo=UTC)
    _seed_entry(
        integration_db_session,
        description="Mensalidade academia",
        value=Decimal("300"),
        due_date=date(2026, 4, 28),
    )
    _seed_entry(
        integration_db_session,
        description="Mensalidade clube",
        value=Decimal("300"),
        due_date=date(2026, 4, 28),
    )

    class AmbiguousEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            mapping = {
                "Mensalidade": [1.0, 0.0],
                "Mensalidade academia": [0.6, 0.8],
                "Mensalidade clube": [0.58, 0.81],
            }
            return [mapping[t] for t in texts]

    svc = ExpensesService(integration_db_session, embedder=AmbiguousEmbedder())
    result = svc.apply_statement_parse(
        _result(
            _parsed(
                "Mensalidade",
                value=Decimal("-300"),
                occurred_at=moment,
            )
        ),
        ingestion_id=ingestion_id,
    )
    assert len(result.pending_questions) == 1
    assert {e.description for e in result.pending_questions[0].entry_candidates} == {
        "Mensalidade academia",
        "Mensalidade clube",
    }
    persisted = integration_db_session.scalars(select(BankTransactionModel)).one()
    assert persisted.entry_id is None  # ambiguous → no assignment


def test_does_not_double_match(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    _seed_entry(
        integration_db_session,
        description="Aluguel",
        value=Decimal("1800"),
        due_date=date(2026, 4, 28),
    )
    result = service.apply_statement_parse(
        _result(
            _parsed(
                "Aluguel A",
                value=Decimal("-1800"),
                occurred_at=datetime(2026, 4, 27, 14, 0, tzinfo=UTC),
                external_id="X1",
            ),
            _parsed(
                "Aluguel B",
                value=Decimal("-1800"),
                occurred_at=datetime(2026, 4, 28, 14, 0, tzinfo=UTC),
                external_id="X2",
            ),
        ),
        ingestion_id=ingestion_id,
    )
    assert len(result.entries_marked_paid) == 1


def test_attaches_ingestion_id(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    service.apply_statement_parse(
        _result(_parsed("Cinema", value=Decimal("-50"))),
        ingestion_id=ingestion_id,
    )
    persisted = integration_db_session.scalars(select(BankTransactionModel)).one()
    assert persisted.ingestion_id == ingestion_id


def test_does_not_commit(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    service.apply_statement_parse(
        _result(_parsed("Cinema", value=Decimal("-50"))),
        ingestion_id=ingestion_id,
    )
    integration_db_session.rollback()
    count = integration_db_session.scalar(
        select(func.count()).select_from(BankTransactionModel)
    )
    assert count == 0


def test_outflow_value_sign_normalization(
    integration_db_session: Session, ingestion_id: str, service: ExpensesService
):
    _seed_entry(
        integration_db_session,
        description="Aluguel",
        value=Decimal("1800"),
        due_date=date(2026, 4, 28),
    )
    result = service.apply_statement_parse(
        _result(
            _parsed(
                "Aluguel",
                value=Decimal("-1800"),
                occurred_at=datetime(2026, 4, 27, tzinfo=UTC),
            )
        ),
        ingestion_id=ingestion_id,
    )
    assert len(result.entries_marked_paid) == 1


def test_uses_default_embedder_when_none_provided(
    integration_db_session: Session, ingestion_id: str
):
    """Default HashingEmbedder kicks in when no embedder is passed."""
    service = ExpensesService(integration_db_session)
    result = service.apply_statement_parse(
        _result(_parsed("Cinema", value=Decimal("-50"))),
        ingestion_id=ingestion_id,
    )
    assert len(result.created_transactions) == 1


def test_entry_repo_list_open_within_excludes_paid(
    integration_db_session: Session,
):
    _seed_entry(
        integration_db_session,
        description="Aluguel",
        value=Decimal("1800"),
        due_date=date(2026, 4, 28),
        paid=False,
    )
    _seed_entry(
        integration_db_session,
        description="Internet",
        value=Decimal("100"),
        due_date=date(2026, 4, 28),
        paid=True,
    )
    repo = FixedExpenseEntryRepository(integration_db_session)
    open_entries = repo.list_open_within(
        since=date(2026, 4, 1), until=date(2026, 4, 30)
    )
    assert {e.description for e in open_entries} == {"Aluguel"}
