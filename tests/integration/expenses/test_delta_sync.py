from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.expenses.repository import FixedExpenseTemplateRepository
from polaris.expenses.service import ExpensesService
from polaris.infra.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.ingestion.parsers.spreadsheet import (
    ParsedFixedExpenseRow,
    SpreadsheetParseResult,
)


def _result(*rows: ParsedFixedExpenseRow) -> SpreadsheetParseResult:
    return SpreadsheetParseResult(rows=list(rows), flagged=[], total_input_rows=len(rows))


def _row(
    description: str, *, value: Decimal = Decimal("100"), due_day: int = 5
) -> ParsedFixedExpenseRow:
    return ParsedFixedExpenseRow(description=description, due_day=due_day, value=value, raw_row={})


class FixedEmbedder:
    """Embedder where unrelated descriptions are orthogonal — exact match only."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_orthogonal(t) for t in texts]


def _orthogonal(text: str) -> list[float]:
    # Encode each text in a unique slot so similarity between any two distinct
    # texts is zero — service tests focus on exact-match path. Length must be
    # consistent across calls within one plan_delta invocation.
    h = abs(hash(text))
    vec = [0.0] * 64
    vec[h % 64] = 1.0
    return vec


def test_apply_delta_creates_new_template_for_new_row(
    integration_db_session: Session,
):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    result = service.apply_spreadsheet_delta(_result(_row("Aluguel", value=Decimal("2500"))))
    assert len(result.created) == 1
    assert result.created[0].description == "Aluguel"
    assert result.created[0].id is not None
    assert result.updated == [] and result.disabled == []


def test_apply_delta_skips_income_flavored_descriptions(
    integration_db_session: Session,
):
    """Spreadsheets are for OUTFLOWS. A row whose description matches
    salary/renda/holerite must not become a recurring fixed expense, otherwise
    it appears as a R$X "bill" forever and breaks every list/forecast."""
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    result = service.apply_spreadsheet_delta(
        _result(
            _row("Aluguel", value=Decimal("2500")),
            _row("Salário", value=Decimal("30000")),
            _row("Holerite", value=Decimal("5000")),
            _row("Renda extra", value=Decimal("800")),
        )
    )
    created_descriptions = {t.description for t in result.created}
    assert created_descriptions == {"Aluguel"}
    skipped_descriptions = {r.description for r in result.skipped_income}
    assert skipped_descriptions == {"Salário", "Holerite", "Renda extra"}


def test_apply_delta_updates_value_for_changed_row(
    integration_db_session: Session,
):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    service.apply_spreadsheet_delta(_result(_row("Aluguel", value=Decimal("2500"))))
    result = service.apply_spreadsheet_delta(_result(_row("Aluguel", value=Decimal("2700"))))
    assert len(result.updated) == 1
    assert result.updated[0].default_value == Decimal("2700")
    assert result.created == []


def test_apply_delta_disables_missing_row(integration_db_session: Session):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    service.apply_spreadsheet_delta(_result(_row("Aluguel"), _row("Internet")))
    result = service.apply_spreadsheet_delta(_result(_row("Aluguel")))
    assert len(result.disabled) == 1
    assert result.disabled[0].description == "Internet"
    assert result.disabled[0].active is False
    assert result.disabled[0].disabled_at is not None


def test_apply_delta_noop_when_unchanged(integration_db_session: Session):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    service.apply_spreadsheet_delta(_result(_row("Aluguel", value=Decimal("2500"))))
    result = service.apply_spreadsheet_delta(_result(_row("Aluguel", value=Decimal("2500"))))
    assert result.created == []
    assert result.updated == []
    assert len(result.unchanged) == 1


def test_apply_delta_returns_pending_question_for_ambiguous(
    integration_db_session: Session,
):
    repo = FixedExpenseTemplateRepository(integration_db_session)
    from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
    from polaris.infra.db.enums import ExpenseKind

    repo.upsert(
        FixedExpenseTemplate(
            id=None,
            description="Internet residencial",
            category="other",
            due_day=5,
            default_value=Decimal("100"),
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
            active=True,
            created_at=None,
            disabled_at=None,
            ingestion_id=None,
        )
    )
    repo.upsert(
        FixedExpenseTemplate(
            id=None,
            description="Internet pacote pro",
            category="other",
            due_day=5,
            default_value=Decimal("200"),
            kind=ExpenseKind.recurring,
            subscription_subcategory=None,
            commitment_id=None,
            active=True,
            created_at=None,
            disabled_at=None,
            ingestion_id=None,
        )
    )

    class AmbiguousEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            mapping = {
                "Internet": [1.0, 0.0],
                "Internet residencial": [0.78, 0.6258],
                "Internet pacote pro": [0.76, 0.6499],
            }
            return [mapping[t] for t in texts]

    service = ExpensesService(integration_db_session, embedder=AmbiguousEmbedder())
    result = service.apply_spreadsheet_delta(_result(_row("Internet", value=Decimal("150"))))
    assert len(result.pending_questions) == 1
    pq = result.pending_questions[0]
    assert pq.kind == "ambiguous_match"
    assert {c.description for c in pq.candidates} == {
        "Internet residencial",
        "Internet pacote pro",
    }
    # Ambiguous rows are not persisted as new templates.
    descriptions = {
        d for (d,) in integration_db_session.execute(select(FixedExpenseTemplateModel.description))
    }
    assert "Internet" not in descriptions


def test_apply_delta_attaches_ingestion_id(integration_db_session: Session, ingestion_id: str):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    result = service.apply_spreadsheet_delta(
        _result(_row("Aluguel", value=Decimal("2500"))),
        ingestion_id=ingestion_id,
    )
    assert result.created[0].ingestion_id == ingestion_id
    persisted = integration_db_session.scalar(
        select(FixedExpenseTemplateModel).where(
            FixedExpenseTemplateModel.id == result.created[0].id
        )
    )
    assert persisted is not None
    assert persisted.ingestion_id == ingestion_id


def test_service_does_not_commit(integration_db_session: Session):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    service.apply_spreadsheet_delta(_result(_row("Aluguel")))
    integration_db_session.rollback()
    count = integration_db_session.scalar(
        select(func.count()).select_from(FixedExpenseTemplateModel)
    )
    assert count == 0


def test_service_caller_commit_persists(integration_db_session: Session):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    service.apply_spreadsheet_delta(_result(_row("Aluguel")))
    integration_db_session.commit()
    count = integration_db_session.scalar(
        select(func.count()).select_from(FixedExpenseTemplateModel)
    )
    assert count == 1


def test_apply_delta_uses_provided_now_for_disable(
    integration_db_session: Session,
):
    service = ExpensesService(integration_db_session, embedder=FixedEmbedder())
    service.apply_spreadsheet_delta(_result(_row("Aluguel"), _row("Internet")))
    integration_db_session.flush()

    fixed_now = datetime(2026, 4, 28, 12, 0, 0, tzinfo=UTC)
    result = service.apply_spreadsheet_delta(_result(_row("Aluguel")), now=fixed_now)

    assert len(result.disabled) == 1
    persisted_disabled_at = result.disabled[0].disabled_at
    assert persisted_disabled_at is not None
    # SQLite may strip tzinfo; compare by replacing tz first.
    if persisted_disabled_at.tzinfo is None:
        persisted_disabled_at = persisted_disabled_at.replace(tzinfo=UTC)
    assert persisted_disabled_at == fixed_now


def test_apply_delta_uses_default_embedder_when_none_provided(
    integration_db_session: Session,
):
    """Default HashingEmbedder kicks in when no embedder is passed — happy path."""
    service = ExpensesService(integration_db_session)
    result = service.apply_spreadsheet_delta(_result(_row("Aluguel")))
    assert len(result.created) == 1
