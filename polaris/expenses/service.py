from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from loguru import logger
from sqlalchemy.orm import Session

from polaris.db.enums import ExpenseKind
from polaris.expenses._embeddings import Embedder, HashingEmbedder
from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.domain.services.delta_sync_planner import (
    ParsedFixedExpenseRow as PlannerRow,
)
from polaris.expenses.domain.services.delta_sync_planner import (
    plan_delta,
)
from polaris.expenses.domain.services.statement_matcher import (
    MatcherParsedTransaction,
    plan_statement,
)
from polaris.expenses.repository import (
    BankTransactionRepository,
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.ingestion.parsers.spreadsheet import (
    ParsedFixedExpenseRow,
    SpreadsheetParseResult,
)
from polaris.ingestion.parsers.statement import (
    ParsedTransaction,
    StatementParseResult,
)


@dataclass
class PendingQuestion:
    parsed_row: ParsedFixedExpenseRow
    candidates: list[FixedExpenseTemplate]
    kind: Literal["ambiguous_match"] = "ambiguous_match"


@dataclass
class DeltaSyncResult:
    created: list[FixedExpenseTemplate] = field(default_factory=list)
    updated: list[FixedExpenseTemplate] = field(default_factory=list)
    disabled: list[FixedExpenseTemplate] = field(default_factory=list)
    unchanged: list[FixedExpenseTemplate] = field(default_factory=list)
    pending_questions: list[PendingQuestion] = field(default_factory=list)


class ExpensesService:
    def __init__(self, session: Session, embedder: Embedder | None = None) -> None:
        self._session = session
        self._repo = FixedExpenseTemplateRepository(session)
        self._embedder = embedder or HashingEmbedder()

    def apply_spreadsheet_delta(
        self,
        parse_result: SpreadsheetParseResult,
        *,
        ingestion_id: str | None = None,
        now: datetime | None = None,
    ) -> DeltaSyncResult:
        effective_now = now or datetime.now(UTC)
        existing = self._repo.list_all()

        planner_rows = [
            PlannerRow(
                description=r.description,
                due_day=r.due_day,
                value=r.value,
                raw_row=r.raw_row,
            )
            for r in parse_result.rows
        ]
        decisions = plan_delta(
            parsed_rows=planner_rows,
            existing_templates=existing,
            embedder=self._embedder,
        )

        # Map planner row → original parsed row so PendingQuestion exposes the
        # exact ingestion-side dataclass to feature 25.
        parsed_by_desc = {r.description.lower(): r for r in parse_result.rows}

        result = DeltaSyncResult()
        for d in decisions:
            if d.action == "create":
                assert d.parsed_row is not None
                tpl = FixedExpenseTemplate(
                    id=None,
                    description=d.parsed_row.description,
                    category="other",
                    due_day=d.parsed_row.due_day,
                    default_value=d.parsed_row.value,
                    kind=ExpenseKind.recurring,
                    subscription_subcategory=None,
                    commitment_id=None,
                    active=True,
                    created_at=None,
                    disabled_at=None,
                    ingestion_id=ingestion_id,
                )
                created = self._repo.upsert(tpl)
                result.created.append(created)
                logger.info(
                    "delta_sync: created template description={} value={}",
                    created.description,
                    created.default_value,
                )

            elif d.action == "update_value":
                assert d.existing_template is not None
                assert d.parsed_row is not None
                t = d.existing_template
                changed = t.update_default_value(d.parsed_row.value)
                if changed:
                    saved = self._repo.save(t)
                    result.updated.append(saved)
                    logger.info(
                        "delta_sync: updated template description={} new_value={}",
                        t.description,
                        t.default_value,
                    )
                else:
                    result.unchanged.append(t)

            elif d.action == "disable":
                assert d.existing_template is not None
                t = d.existing_template
                t.disable(effective_now)
                saved = self._repo.save(t)
                result.disabled.append(saved)
                logger.info(
                    "delta_sync: disabled template description={}", t.description
                )

            elif d.action == "noop":
                if d.existing_template is not None:
                    result.unchanged.append(d.existing_template)

            elif d.action == "ambiguous":
                assert d.parsed_row is not None
                parsed = parsed_by_desc.get(d.parsed_row.description.lower())
                if parsed is None:
                    parsed = ParsedFixedExpenseRow(
                        description=d.parsed_row.description,
                        due_day=d.parsed_row.due_day,
                        value=d.parsed_row.value,
                        raw_row=d.parsed_row.raw_row,
                    )
                result.pending_questions.append(
                    PendingQuestion(parsed_row=parsed, candidates=d.candidates)
                )
                logger.warning(
                    "delta_sync: ambiguous match for {} ({} candidates, top sim={})",
                    d.parsed_row.description,
                    len(d.candidates),
                    d.similarity_score,
                )

        return result

    def apply_statement_parse(
        self,
        parse: StatementParseResult,
        *,
        ingestion_id: str,
        now: datetime | None = None,
    ) -> "StatementApplyResult":
        result = StatementApplyResult()
        if not parse.transactions:
            return result

        effective_now = now or datetime.now(UTC)
        tx_repo = BankTransactionRepository(self._session)
        entry_repo = FixedExpenseEntryRepository(self._session)

        timestamps = [t.occurred_at for t in parse.transactions]
        since = min(timestamps) - timedelta(days=1)
        until = max(timestamps) + timedelta(days=1)
        existing_txs = tx_repo.list_for_dedup_window(since=since, until=until)

        dates = [t.occurred_at.date() for t in parse.transactions]
        entry_since = min(dates) - timedelta(days=5)
        entry_until = max(dates) + timedelta(days=5)
        open_entries = entry_repo.list_open_within(
            since=entry_since, until=entry_until
        )

        narrow_parsed = [
            MatcherParsedTransaction(
                occurred_at=tx.occurred_at,
                value=tx.value,
                description=tx.description,
                raw_description=tx.raw_description,
                external_id=tx.external_id,
                pending=tx.pending,
            )
            for tx in parse.transactions
        ]

        decisions = plan_statement(
            parsed=narrow_parsed,
            existing_transactions=existing_txs,
            open_entries=open_entries,
            embedder=self._embedder,
        )

        # Map narrow → original parsed transaction so PendingQuestion exposes
        # the ingestion-side dataclass to feature 25.
        original_by_idx = list(parse.transactions)

        for idx, decision in enumerate(decisions):
            tx = decision.parsed_tx
            original = original_by_idx[idx]

            if decision.action == "duplicate":
                result.duplicates += 1
                continue

            if decision.action == "ambiguous_match":
                # Persist the transaction without an entry assignment, then
                # surface the candidates so feature 25 can resolve.
                persisted = self._persist_transaction(
                    tx_repo=tx_repo,
                    parsed=tx,
                    existing=decision.existing_tx,
                    ingestion_id=ingestion_id,
                    entry_id=None,
                )
                if decision.existing_tx is not None:
                    result.updated_transactions.append(persisted)
                else:
                    result.created_transactions.append(persisted)
                result.pending_questions.append(
                    StatementPendingQuestion(
                        parsed_tx=original,
                        entry_candidates=decision.entry_candidates,
                    )
                )
                logger.warning(
                    "statement: ambiguous_match desc={} ({} candidates)",
                    tx.description,
                    len(decision.entry_candidates),
                )
                continue

            entry_id = (
                decision.entry_match.id if decision.entry_match is not None else None
            )
            persisted = self._persist_transaction(
                tx_repo=tx_repo,
                parsed=tx,
                existing=decision.existing_tx,
                ingestion_id=ingestion_id,
                entry_id=entry_id,
            )
            if decision.action == "update_pending":
                result.updated_transactions.append(persisted)
            else:
                result.created_transactions.append(persisted)

            if decision.entry_match is not None:
                if decision.entry_match.mark_paid(effective_now):
                    saved_entry = entry_repo.save(decision.entry_match)
                else:
                    saved_entry = decision.entry_match
                result.entries_marked_paid.append(saved_entry)

        logger.info(
            "statement: created={} updated={} duplicates={} matched_entries={} pending={}",
            len(result.created_transactions),
            len(result.updated_transactions),
            result.duplicates,
            len(result.entries_marked_paid),
            len(result.pending_questions),
        )
        return result

    def materialize_month(
        self,
        reference_month: str,
        *,
        now: datetime | None = None,
    ) -> "MaterializationResult":
        """Materialise active templates into `fixed_expense_entry` rows for
        the given month. Idempotent — re-runs preserve `paid`/`paid_at`."""
        from polaris.expenses._dates import due_date_for_month

        _ = now  # reserved for symmetry with other apply_* signatures
        result = MaterializationResult(reference_month=reference_month)

        active_templates = self._repo.list_active()
        all_templates = self._repo.list_all()
        result.skipped_inactive = len(all_templates) - len(active_templates)

        entry_repo = FixedExpenseEntryRepository(self._session)
        logger.info(
            "materialize_month: starting for {} ({} active templates)",
            reference_month,
            len(active_templates),
        )
        for tpl in active_templates:
            entry = FixedExpenseEntry(
                id=None,
                template_id=tpl.id,
                reference_month=reference_month,
                description=tpl.description,
                category=tpl.category,
                due_date=due_date_for_month(reference_month, tpl.due_day),
                value=tpl.default_value,
                paid=False,
                paid_at=None,
            )
            persisted, created = entry_repo.upsert_or_skip(entry)
            if created:
                result.created.append(persisted)
            else:
                result.skipped_existing += 1

        logger.info(
            "materialize_month: completed for {} "
            "(created={}, skipped_existing={}, skipped_inactive={})",
            reference_month,
            len(result.created),
            result.skipped_existing,
            result.skipped_inactive,
        )
        return result

    @staticmethod
    def _persist_transaction(
        *,
        tx_repo: BankTransactionRepository,
        parsed: MatcherParsedTransaction,
        existing: BankTransaction | None,
        ingestion_id: str,
        entry_id: str | None,
    ) -> BankTransaction:
        if existing is None:
            entity = BankTransaction(
                id=None,
                occurred_at=parsed.occurred_at,
                value=parsed.value,
                description=parsed.description,
                raw_description=parsed.raw_description,
                category="other",
                external_id=parsed.external_id,
                entry_id=entry_id,
                ingestion_id=ingestion_id,
            )
            return tx_repo.upsert(entity)

        existing.update_status(value=parsed.value, description=parsed.description)
        existing.occurred_at = parsed.occurred_at
        existing.raw_description = parsed.raw_description
        if entry_id is not None and existing.entry_id != entry_id:
            existing.assign_to_entry(entry_id)
        return tx_repo.save(existing)


@dataclass
class MaterializationResult:
    created: list[FixedExpenseEntry] = field(default_factory=list)
    skipped_existing: int = 0
    skipped_inactive: int = 0
    reference_month: str = ""


@dataclass
class StatementPendingQuestion:
    parsed_tx: ParsedTransaction
    entry_candidates: list[FixedExpenseEntry]
    kind: Literal["ambiguous_match"] = "ambiguous_match"


@dataclass
class StatementApplyResult:
    created_transactions: list[BankTransaction] = field(default_factory=list)
    updated_transactions: list[BankTransaction] = field(default_factory=list)
    duplicates: int = 0
    entries_marked_paid: list[FixedExpenseEntry] = field(default_factory=list)
    pending_questions: list[StatementPendingQuestion] = field(default_factory=list)
