"""Integration tests for accent-insensitive matching, auto-materialisation on
spreadsheet upload, and the friendly-error classification in
`ExpensesService._resolve_open_entry`."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.expenses.domain.exceptions import (
    EntryAlreadyPaidError,
    EntryNotMaterializedError,
    NoMatchingTemplateError,
)
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.repository import (
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.expenses.service import ExpensesService
from polaris.infra.db.enums import ExpenseKind
from polaris.infra.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.ingestion.parsers.spreadsheet import (
    ParsedFixedExpenseRow,
    SpreadsheetParseResult,
)


class _OrthogonalEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_one_hot(t) for t in texts]


def _one_hot(text: str) -> list[float]:
    h = abs(hash(text))
    vec = [0.0] * 64
    vec[h % 64] = 1.0
    return vec


def _seed_template(session: Session, *, description: str, due_day: int = 10) -> str:
    saved = FixedExpenseTemplateRepository(session).upsert(
        FixedExpenseTemplate(
            id=None,
            description=description,
            category="other",
            due_day=due_day,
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
    return saved.id


def _spreadsheet(rows: list[ParsedFixedExpenseRow]) -> SpreadsheetParseResult:
    return SpreadsheetParseResult(rows=rows, flagged=[], total_input_rows=len(rows))


# ---------------------------------------------------------------------------
# Accent-insensitive matching
# ---------------------------------------------------------------------------


def test_find_open_by_description_matches_across_accents(
    integration_db_session: Session,
):
    """User says "Condomínio" (with accent), template stored as "Condominio"."""
    _seed_template(integration_db_session, description="Condominio")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-05")

    entry_repo = FixedExpenseEntryRepository(integration_db_session)
    matches = entry_repo.find_open_by_description("Condomínio", "2026-05")
    assert len(matches) == 1
    assert matches[0].description == "Condominio"


def test_find_open_by_description_matches_uppercase_with_accent(
    integration_db_session: Session,
):
    _seed_template(integration_db_session, description="Cartão")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-05")

    entry_repo = FixedExpenseEntryRepository(integration_db_session)
    matches = entry_repo.find_open_by_description("CARTAO", "2026-05")
    assert len(matches) == 1


def test_find_active_by_description_like_matches_across_accents(
    integration_db_session: Session,
):
    _seed_template(integration_db_session, description="Empréstimo Inter")
    repo = FixedExpenseTemplateRepository(integration_db_session)
    matches = repo.find_active_by_description_like("emprestimo")
    assert len(matches) == 1
    assert matches[0].description == "Empréstimo Inter"


def test_find_in_month_by_description_returns_paid_when_accent_differs(
    integration_db_session: Session,
):
    _seed_template(integration_db_session, description="Condominio")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-05")
    service.mark_paid(
        description="Condominio",
        reference_month="2026-05",
        now=datetime.now(UTC),
    )

    entry_repo = FixedExpenseEntryRepository(integration_db_session)
    matches = entry_repo.find_in_month_by_description("Condomínio", "2026-05")
    assert len(matches) == 1
    assert matches[0].paid is True


# ---------------------------------------------------------------------------
# mark_paid → friendly error classification
# ---------------------------------------------------------------------------


def test_mark_paid_raises_no_matching_template_when_template_absent(
    integration_db_session: Session,
):
    service = ExpensesService(integration_db_session)
    with pytest.raises(NoMatchingTemplateError) as exc_info:
        service.mark_paid(
            description="Condomínio",
            reference_month="2026-05",
            now=datetime.now(UTC),
        )
    assert exc_info.value.description == "Condomínio"


def test_mark_paid_raises_not_materialised_when_template_exists_but_no_entry(
    integration_db_session: Session,
):
    _seed_template(integration_db_session, description="Condominio")
    service = ExpensesService(integration_db_session)
    # Don't materialise — simulate a template added after the monthly cron tick.
    with pytest.raises(EntryNotMaterializedError) as exc_info:
        service.mark_paid(
            description="Condomínio",
            reference_month="2026-05",
            now=datetime.now(UTC),
        )
    assert exc_info.value.description == "Condomínio"
    assert exc_info.value.reference_month == "2026-05"


def test_mark_paid_raises_already_paid_when_entry_is_paid(
    integration_db_session: Session,
):
    _seed_template(integration_db_session, description="Condominio")
    service = ExpensesService(integration_db_session)
    service.materialize_month("2026-05")
    service.mark_paid(
        description="Condominio",
        reference_month="2026-05",
        now=datetime.now(UTC),
    )

    with pytest.raises(EntryAlreadyPaidError):
        service.mark_paid(
            description="Condomínio",
            reference_month="2026-05",
            now=datetime.now(UTC),
        )


# ---------------------------------------------------------------------------
# Auto-materialisation on spreadsheet upload
# ---------------------------------------------------------------------------


def test_apply_spreadsheet_delta_auto_materialises_current_month_for_new_templates(
    integration_db_session: Session,
):
    service = ExpensesService(integration_db_session, embedder=_OrthogonalEmbedder())
    fixed_now = datetime(2026, 5, 6, 14, 0, tzinfo=UTC)
    parse = _spreadsheet(
        [
            ParsedFixedExpenseRow(
                description="Condomínio",
                due_day=10,
                value=Decimal("688"),
                raw_row={},
            ),
            ParsedFixedExpenseRow(
                description="Imposto",
                due_day=20,
                value=Decimal("2400"),
                raw_row={},
            ),
        ]
    )
    result = service.apply_spreadsheet_delta(parse, now=fixed_now)
    assert len(result.created) == 2

    count = integration_db_session.scalar(
        select(func.count())
        .select_from(FixedExpenseEntryModel)
        .where(FixedExpenseEntryModel.reference_month == "2026-05")
    )
    assert count == 2

    # And mark_paid should now succeed for the just-uploaded template.
    entry = service.mark_paid(
        description="Condomínio",
        reference_month="2026-05",
        now=fixed_now,
    )
    assert entry.paid is True


def test_apply_spreadsheet_delta_does_not_materialise_when_only_updates(
    integration_db_session: Session,
):
    service = ExpensesService(integration_db_session, embedder=_OrthogonalEmbedder())
    fixed_now = datetime(2026, 5, 6, 14, 0, tzinfo=UTC)
    # First upload — creates template + materialises.
    service.apply_spreadsheet_delta(
        _spreadsheet(
            [
                ParsedFixedExpenseRow(
                    description="Aluguel",
                    due_day=5,
                    value=Decimal("2500"),
                    raw_row={},
                )
            ]
        ),
        now=fixed_now,
    )
    initial_count = integration_db_session.scalar(
        select(func.count()).select_from(FixedExpenseEntryModel)
    )

    # Second upload — same description, new value → update_value (no create).
    result = service.apply_spreadsheet_delta(
        _spreadsheet(
            [
                ParsedFixedExpenseRow(
                    description="Aluguel",
                    due_day=5,
                    value=Decimal("2700"),
                    raw_row={},
                )
            ]
        ),
        now=fixed_now,
    )
    assert result.created == []
    assert len(result.updated) == 1

    final_count = integration_db_session.scalar(
        select(func.count()).select_from(FixedExpenseEntryModel)
    )
    assert final_count == initial_count
