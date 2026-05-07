import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from loguru import logger
from sqlalchemy.orm import Session

from polaris.classification.taxonomy import coerce_category
from polaris.expenses._embeddings import Embedder, HashingEmbedder
from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.exceptions import (
    AmbiguousEntryError,
    EntryAlreadyPaidError,
    EntryHasTemplateError,
    EntryNotFoundError,
    EntryNotMaterializedError,
    InvalidTemplateError,
    NoMatchingTemplateError,
    TemplateAlreadyDisabledError,
    TemplateNotFoundError,
)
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
from polaris.infra.db.enums import ExpenseKind, SubscriptionSubcategory, TransactionCategory
from polaris.ingestion.parsers.spreadsheet import (
    ParsedFixedExpenseRow,
    SpreadsheetParseResult,
)
from polaris.ingestion.parsers.statement import (
    ParsedTransaction,
    StatementParseResult,
)

_INCOME_DESCRIPTION_RE = re.compile(
    r"\b(sal[áa]rio|renda|ganho|faturamento|holerite|prolabore|pr[óo][- ]?labore)\b",
    re.IGNORECASE,
)


def _looks_like_income(description: str) -> bool:
    return _INCOME_DESCRIPTION_RE.search(description) is not None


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
    skipped_income: list[ParsedFixedExpenseRow] = field(default_factory=list)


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
                if _looks_like_income(d.parsed_row.description):
                    # The fixed-expense sheet is for OUTFLOWS; salary/renda rows
                    # belong in user_income_history (tool: set_monthly_income).
                    # Without this guard the row becomes a recurring R$X "expense"
                    # that distorts every list/forecast.
                    logger.warning(
                        "delta_sync: skipping income-flavored row description={!r} "
                        "value={} — register income via set_monthly_income",
                        d.parsed_row.description,
                        d.parsed_row.value,
                    )
                    parsed = parsed_by_desc.get(d.parsed_row.description.lower())
                    if parsed is None:
                        parsed = ParsedFixedExpenseRow(
                            description=d.parsed_row.description,
                            due_day=d.parsed_row.due_day,
                            value=d.parsed_row.value,
                            raw_row=d.parsed_row.raw_row,
                        )
                    result.skipped_income.append(parsed)
                    continue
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
                logger.info("delta_sync: disabled template description={}", t.description)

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

        if result.created:
            current_month = effective_now.strftime("%Y-%m")
            self.materialize_month(current_month, now=effective_now)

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
        open_entries = entry_repo.list_open_within(since=entry_since, until=entry_until)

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

            entry_id = decision.entry_match.id if decision.entry_match is not None else None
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
            if tpl.category == TransactionCategory.income.value:
                # Income belongs in user_income_history, never in fixed_expense_entry.
                # Skip defensively so legacy or bypassed templates don't auto-recreate
                # an outflow row every month.
                logger.warning(
                    "materialize_month: skipping income-category template id={} "
                    "description={!r} — income is not an outflow",
                    tpl.id,
                    tpl.description,
                )
                result.skipped_income += 1
                continue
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
            "(created={}, skipped_existing={}, skipped_inactive={}, skipped_income={})",
            reference_month,
            len(result.created),
            result.skipped_existing,
            result.skipped_inactive,
            result.skipped_income,
        )
        return result

    def list_entries(
        self,
        reference_month: str,
        *,
        paid: bool | None = None,
        category: str | None = None,
    ) -> list[FixedExpenseEntry]:
        repo = FixedExpenseEntryRepository(self._session)
        return repo.list_by_month(reference_month, paid=paid, category=category)

    def _resolve_open_entry(
        self,
        *,
        entry_id: str | None,
        description: str | None,
        reference_month: str,
    ) -> FixedExpenseEntry:
        entry_repo = FixedExpenseEntryRepository(self._session)
        if entry_id is not None:
            entry = entry_repo.find_by_id(entry_id)
            if entry is None:
                raise EntryNotFoundError(f"entry {entry_id!r} not found")
            return entry
        assert description is not None
        candidates = entry_repo.find_open_by_description(description, reference_month)
        if candidates:
            if len(candidates) > 1:
                raise AmbiguousEntryError(candidates)
            return candidates[0]

        in_month = entry_repo.find_in_month_by_description(description, reference_month)
        if in_month and all(e.paid for e in in_month):
            raise EntryAlreadyPaidError(
                f"entry matching {description!r} in {reference_month} is already paid"
            )
        templates = self._repo.find_active_by_description_like(description)
        if templates:
            raise EntryNotMaterializedError(description, reference_month)
        raise NoMatchingTemplateError(description)

    def mark_paid(
        self,
        *,
        entry_id: str | None = None,
        description: str | None = None,
        reference_month: str | None = None,
        now: datetime,
    ) -> FixedExpenseEntry:
        ref = reference_month or now.strftime("%Y-%m")
        entry = self._resolve_open_entry(
            entry_id=entry_id, description=description, reference_month=ref
        )
        entry.mark_paid(now)
        entry_repo = FixedExpenseEntryRepository(self._session)
        return entry_repo.save(entry)

    def update_entry_value(
        self,
        *,
        entry_id: str | None = None,
        description: str | None = None,
        reference_month: str | None = None,
        new_value: Decimal,
        now: datetime,
    ) -> tuple[FixedExpenseEntry, Decimal]:
        ref = reference_month or now.strftime("%Y-%m")
        entry = self._resolve_open_entry(
            entry_id=entry_id, description=description, reference_month=ref
        )
        old = entry.value
        entry_repo = FixedExpenseEntryRepository(self._session)
        entry_repo.update_value(entry.id, new_value)
        entry.value = new_value
        return entry, old

    def add_template(
        self,
        *,
        description: str,
        default_value: Decimal,
        due_day: int,
        category: str,
        kind: ExpenseKind = ExpenseKind.recurring,
        subscription_subcategory: SubscriptionSubcategory | None = None,
        commitment_id: str | None = None,
        now: datetime,
    ) -> FixedExpenseTemplate:
        existing = self._repo.find_by_description(description)
        if existing is not None:
            raise InvalidTemplateError(
                f"template already exists with description {existing.description!r}"
            )
        coerce_category(category)
        template = FixedExpenseTemplate(
            id=None,
            description=description,
            category=category,
            due_day=due_day,
            default_value=default_value,
            kind=kind,
            subscription_subcategory=subscription_subcategory,
            commitment_id=commitment_id,
            active=True,
            created_at=None,
            disabled_at=None,
            ingestion_id=None,
        )
        return self._repo.upsert(template)

    def _resolve_template(
        self,
        *,
        template_id: str | None,
        description: str | None,
        active_only: bool = False,
    ) -> FixedExpenseTemplate:
        if template_id is not None:
            template = self._repo.find_by_id(template_id)
            if template is None:
                raise TemplateNotFoundError(f"template {template_id!r} not found")
            return template
        assert description is not None
        if active_only:
            template = self._repo.find_active_by_description(description)
        else:
            template = self._repo.find_by_description(description)
        if template is None:
            raise TemplateNotFoundError(f"no template matching {description!r}")
        return template

    def resolve_template(
        self,
        *,
        template_id: str | None = None,
        description: str | None = None,
    ) -> FixedExpenseTemplate:
        return self._resolve_template(template_id=template_id, description=description)

    def update_template(
        self,
        *,
        template_id: str | None = None,
        description: str | None = None,
        new_default_value: Decimal | None = None,
        new_due_day: int | None = None,
        new_category: str | None = None,
    ) -> tuple[FixedExpenseTemplate, dict]:
        template = self._resolve_template(template_id=template_id, description=description)
        old: dict = {}
        new: dict = {}
        if new_default_value is not None and new_default_value != template.default_value:
            old["default_value"] = template.default_value
            new["default_value"] = new_default_value
        if new_due_day is not None and new_due_day != template.due_day:
            old["due_day"] = template.due_day
            new["due_day"] = new_due_day
        if new_category is not None and new_category != template.category:
            coerce_category(new_category)
            old["category"] = template.category
            new["category"] = new_category
        updated = self._repo.update_fields(
            template.id,
            default_value=new_default_value,
            due_day=new_due_day,
            category=new_category,
        )
        return updated, {"old": old, "new": new}

    def disable_template(
        self,
        *,
        template_id: str | None = None,
        description: str | None = None,
        confirmed: bool,
        now: datetime,
    ) -> tuple[FixedExpenseTemplate, int]:
        """Disable a template and cascade-delete its unpaid entries (paid ones
        stay as historical truth). Returns the disabled template plus the count
        of entries removed so callers can surface that to the user — without
        the cascade, "list expenses" would still show the bill the user just
        disabled and look broken."""
        if not confirmed:
            raise PermissionError("disable_template requires confirmation")
        template = self._resolve_template(template_id=template_id, description=description)
        if not template.active:
            raise TemplateAlreadyDisabledError(template.description)
        entry_repo = FixedExpenseEntryRepository(self._session)
        deleted = entry_repo.delete_unpaid_by_template(template.id)
        disabled = self._repo.disable(template.id, now=now)
        return disabled, deleted

    def add_one_shot_entry(
        self,
        *,
        description: str,
        value: Decimal,
        due_date: date,
        category: str,
    ) -> FixedExpenseEntry:
        coerce_category(category)
        reference_month = due_date.strftime("%Y-%m")
        entry = FixedExpenseEntry(
            id=None,
            template_id=None,
            reference_month=reference_month,
            description=description,
            category=category,
            due_date=due_date,
            value=value,
            paid=False,
            paid_at=None,
        )
        entry_repo = FixedExpenseEntryRepository(self._session)
        return entry_repo.save(entry)

    def delete_one_shot_entry(
        self,
        *,
        entry_id: str | None = None,
        description: str | None = None,
        reference_month: str | None = None,
        now: datetime,
    ) -> FixedExpenseEntry:
        """Hard-delete a one-shot fixed_expense_entry (template_id=null).
        Refuses to delete entries materialised from a template — disable the
        template instead, otherwise next month's materialisation would silently
        recreate the row."""
        ref = reference_month or now.strftime("%Y-%m")
        entry = self._resolve_entry_any_paid_status(
            entry_id=entry_id, description=description, reference_month=ref
        )
        if entry.template_id is not None:
            assert entry.id is not None
            raise EntryHasTemplateError(entry.id, entry.template_id)
        entry_repo = FixedExpenseEntryRepository(self._session)
        assert entry.id is not None
        entry_repo.delete(entry.id)
        return entry

    def _resolve_entry_any_paid_status(
        self,
        *,
        entry_id: str | None,
        description: str | None,
        reference_month: str,
    ) -> FixedExpenseEntry:
        """Like `_resolve_open_entry`, but matches both paid and unpaid entries.
        Used by destructive operations (delete) where the user may legitimately
        target an already-paid record."""
        entry_repo = FixedExpenseEntryRepository(self._session)
        if entry_id is not None:
            entry = entry_repo.find_by_id(entry_id)
            if entry is None:
                raise EntryNotFoundError(f"entry {entry_id!r} not found")
            return entry
        assert description is not None
        candidates = entry_repo.find_in_month_by_description(description, reference_month)
        if not candidates:
            templates = self._repo.find_active_by_description_like(description)
            if templates:
                raise EntryNotMaterializedError(description, reference_month)
            raise NoMatchingTemplateError(description)
        if len(candidates) > 1:
            raise AmbiguousEntryError(candidates)
        return candidates[0]

    def find_entries_by_description(
        self,
        *,
        description: str,
        months_back: int = 12,
        now: datetime,
    ) -> list[FixedExpenseEntry]:
        """Search entries across the last N months by description (accent- and
        case-insensitive). Spans paid and unpaid; templated and one-shot."""
        today = now.date()
        until_year, until_month = today.year, today.month
        year, month = until_year, until_month
        for _ in range(months_back - 1):
            month -= 1
            if month <= 0:
                month += 12
                year -= 1
        since_month = f"{year:04d}-{month:02d}"
        until_month_str = f"{until_year:04d}-{until_month:02d}"
        entry_repo = FixedExpenseEntryRepository(self._session)
        return entry_repo.find_in_range_by_description(
            description, since_month=since_month, until_month=until_month_str
        )

    def list_templates(self, *, include_inactive: bool = False) -> list[FixedExpenseTemplate]:
        if include_inactive:
            return self._repo.list_all()
        return self._repo.list_active()

    def get_template_history(
        self,
        *,
        template_id: str | None = None,
        description: str | None = None,
        months_back: int = 12,
    ) -> tuple[FixedExpenseTemplate, list[FixedExpenseEntry]]:
        template = self._resolve_template(template_id=template_id, description=description)
        entry_repo = FixedExpenseEntryRepository(self._session)
        entries = entry_repo.find_by_template_recent(template.id, months_back=months_back)
        return template, entries

    @staticmethod
    def _month_range(reference_month: str) -> tuple[date, date]:
        import calendar as _cal

        from polaris.expenses._dates import parse_year_month

        year, month = parse_year_month(reference_month)
        last_day = _cal.monthrange(year, month)[1]
        return date(year, month, 1), date(year, month, last_day)

    def find_transactions(
        self,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        category: str | None = None,
        min_value: Decimal | None = None,
        max_value: Decimal | None = None,
        limit: int = 50,
        offset: int = 0,
        now: datetime,
    ) -> tuple[list[BankTransaction], int, date, date]:
        if date_from is None and date_to is None:
            df, dt = self._month_range(now.strftime("%Y-%m"))
        elif date_from is not None and date_to is None:
            df = date_from
            dt = date_from
        elif date_from is None and date_to is not None:
            df = date_to
            dt = date_to
        else:
            df, dt = date_from, date_to
        tx_repo = BankTransactionRepository(self._session)
        rows, total = tx_repo.query(
            date_from=df,
            date_to=dt,
            category=category,
            min_value=min_value,
            max_value=max_value,
            limit=limit,
            offset=offset,
        )
        return rows, total, df, dt

    def aggregate_spend_by_category(
        self,
        *,
        reference_month: str | None = None,
        months_back: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        now: datetime,
    ) -> tuple[dict[str, Decimal], date, date]:
        if reference_month is not None:
            df, dt = self._month_range(reference_month)
        elif months_back is not None:
            today = now.date()
            year = today.year
            month = today.month
            for _ in range(months_back - 1):
                month -= 1
                if month <= 0:
                    month += 12
                    year -= 1
            df = date(year, month, 1)
            dt = today
        elif date_from is not None and date_to is not None:
            df, dt = date_from, date_to
        else:
            df, dt = self._month_range(now.strftime("%Y-%m"))
        tx_repo = BankTransactionRepository(self._session)
        agg = tx_repo.aggregate_by_category(date_from=df, date_to=dt)
        return agg, df, dt

    def correct_category(
        self,
        *,
        source_type: Literal["bank_transaction", "credit_card_invoice_line", "fixed_expense_entry"],
        record_id: str,
        new_category: str,
        propagate_to_template: bool = True,
        now: datetime,
    ) -> dict:
        from polaris.cards.repository import (
            CreditCardInvoiceLineRepository,
            CreditCardPurchaseRepository,
        )
        from polaris.classification import normalize_description
        from polaris.classification.repository import (
            TransactionCategoryCacheRepository,
        )

        category_enum = coerce_category(new_category)
        extra: dict = {}
        propagated_count = 0

        if source_type == "bank_transaction":
            tx_repo = BankTransactionRepository(self._session)
            tx = tx_repo.find_by_id(record_id)
            if tx is None:
                raise EntryNotFoundError(f"bank_transaction {record_id!r} not found")
            old = tx.category
            tx_repo.update_category(record_id, new_category)
            desc = tx.description
            updated_table = "bank_transaction"
            extra["transaction_id"] = record_id
        elif source_type == "credit_card_invoice_line":
            line_repo = CreditCardInvoiceLineRepository(self._session)
            purchase_repo = CreditCardPurchaseRepository(self._session)
            line = line_repo.find_by_id(record_id)
            if line is None:
                raise EntryNotFoundError(f"credit_card_invoice_line {record_id!r} not found")
            purchase = purchase_repo.find_by_id(line.purchase_id)
            if purchase is None:
                raise EntryNotFoundError(f"credit_card_purchase {line.purchase_id!r} not found")
            old = purchase.category
            purchase_repo.update_category(line.purchase_id, new_category)
            desc = purchase.description
            updated_table = "credit_card_purchase"
            extra["line_id"] = record_id
            extra["purchase_id"] = line.purchase_id
        elif source_type == "fixed_expense_entry":
            entry_repo = FixedExpenseEntryRepository(self._session)
            entry = entry_repo.find_by_id(record_id)
            if entry is None:
                raise EntryNotFoundError(f"fixed_expense_entry {record_id!r} not found")
            old = entry.category
            entry_repo.update_category(record_id, new_category)
            desc = entry.description
            updated_table = "fixed_expense_entry"
            extra["entry_id"] = record_id
            if propagate_to_template and entry.template_id:
                self._repo.update_fields(entry.template_id, category=new_category)
                current_month = now.strftime("%Y-%m")
                propagated_count = entry_repo.update_category_for_entries_from(
                    entry.template_id,
                    from_month=current_month,
                    new_category=new_category,
                )
                extra["template_id"] = entry.template_id
                extra["propagated"] = True
                extra["entries_updated"] = propagated_count
            else:
                extra["propagated"] = False
                if propagate_to_template and entry.template_id is None:
                    logger.warning(
                        "correct_category: entry {} has no template, propagation skipped",
                        record_id,
                    )
        else:
            raise ValueError(f"unknown source_type: {source_type!r}")

        cache_repo = TransactionCategoryCacheRepository(self._session)
        cache_repo.upsert_user_correction(normalize_description(desc), category_enum, now=now)

        return {
            "old_category": old,
            "new_category": new_category,
            "updated": updated_table,
            "cache_updated": True,
            **extra,
        }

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
    skipped_income: int = 0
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
