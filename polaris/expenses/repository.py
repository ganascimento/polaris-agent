from datetime import date, datetime

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from polaris.db.enums import SubscriptionSubcategory
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel
from polaris.expenses.domain.bank_transaction import BankTransaction
from polaris.expenses.domain.fixed_expense_entry import FixedExpenseEntry
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.mapper import (
    BankTransactionMapper,
    FixedExpenseEntryMapper,
    FixedExpenseTemplateMapper,
)


class FixedExpenseTemplateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_active(self) -> list[FixedExpenseTemplate]:
        rows = self._session.scalars(
            select(FixedExpenseTemplateModel).where(FixedExpenseTemplateModel.active.is_(True))
        ).all()
        return [FixedExpenseTemplateMapper.to_entity(r) for r in rows]

    def list_all(self) -> list[FixedExpenseTemplate]:
        rows = self._session.scalars(select(FixedExpenseTemplateModel)).all()
        return [FixedExpenseTemplateMapper.to_entity(r) for r in rows]

    def find_by_id(self, template_id: str) -> FixedExpenseTemplate | None:
        row = self._session.get(FixedExpenseTemplateModel, template_id)
        return FixedExpenseTemplateMapper.to_entity(row) if row else None

    def set_subscription_subcategory(
        self,
        template_id: str,
        subcategory: SubscriptionSubcategory | None,
    ) -> None:
        self._session.execute(
            update(FixedExpenseTemplateModel)
            .where(FixedExpenseTemplateModel.id == template_id)
            .values(subscription_subcategory=subcategory)
        )
        self._session.flush()

    def find_by_description(self, description: str) -> FixedExpenseTemplate | None:
        row = self._session.scalar(
            select(FixedExpenseTemplateModel).where(
                func.lower(FixedExpenseTemplateModel.description) == description.lower()
            )
        )
        return FixedExpenseTemplateMapper.to_entity(row) if row else None

    def upsert(self, template: FixedExpenseTemplate) -> FixedExpenseTemplate:
        """Idempotent persist by `lower(description)`.

        The UNIQUE constraint on `fixed_expense_template` is functional
        (`lower(description)`). SQLite's `ON CONFLICT (...)` with a functional
        target is fragile in the dialect-level upsert helper, so we fall back
        to the standard select-then-insert/update pattern. Same effect, simpler
        SQL: matches the "find first then save" decision documented in notes.md.
        """
        existing_row = self._session.scalar(
            select(FixedExpenseTemplateModel).where(
                func.lower(FixedExpenseTemplateModel.description) == template.description.lower()
            )
        )
        if existing_row is None:
            row = FixedExpenseTemplateMapper.to_model(template)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return FixedExpenseTemplateMapper.to_entity(row)
        # Preserve server-assigned identity/timestamps when entity comes in
        # without them (typical create-then-upsert flow).
        if template.id is None:
            template.id = existing_row.id
        if template.created_at is None:
            template.created_at = existing_row.created_at
        FixedExpenseTemplateMapper.to_model(template, row=existing_row)
        self._session.flush()
        self._session.refresh(existing_row)
        return FixedExpenseTemplateMapper.to_entity(existing_row)

    def save(self, template: FixedExpenseTemplate) -> FixedExpenseTemplate:
        if template.id is None:
            return self.upsert(template)
        existing_row = self._session.get(FixedExpenseTemplateModel, template.id)
        if existing_row is None:
            row = FixedExpenseTemplateMapper.to_model(template)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return FixedExpenseTemplateMapper.to_entity(row)
        if template.created_at is None:
            template.created_at = existing_row.created_at
        FixedExpenseTemplateMapper.to_model(template, row=existing_row)
        self._session.flush()
        return FixedExpenseTemplateMapper.to_entity(existing_row)


class BankTransactionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_for_dedup_window(self, *, since: datetime, until: datetime) -> list[BankTransaction]:
        rows = self._session.scalars(
            select(BankTransactionModel).where(
                BankTransactionModel.occurred_at >= since,
                BankTransactionModel.occurred_at <= until,
            )
        ).all()
        return [BankTransactionMapper.to_entity(r) for r in rows]

    def find_by_external_id(self, external_id: str) -> BankTransaction | None:
        row = self._session.scalar(
            select(BankTransactionModel).where(BankTransactionModel.external_id == external_id)
        )
        return BankTransactionMapper.to_entity(row) if row else None

    def find_by_natural_key(
        self, occurred_at: datetime, value, description: str
    ) -> BankTransaction | None:
        row = self._session.scalar(
            select(BankTransactionModel).where(
                BankTransactionModel.occurred_at == occurred_at,
                BankTransactionModel.value == value,
                func.lower(BankTransactionModel.description) == description.lower(),
            )
        )
        return BankTransactionMapper.to_entity(row) if row else None

    def upsert(self, tx: BankTransaction) -> BankTransaction:
        """Persist a bank transaction.

        - `external_id` populated → upsert by `external_id` (UNIQUE partial)
        - `external_id is None` → INSERT directly. Dedup against natural key
          is the planner's job; here we trust the caller already filtered.
        """
        if tx.external_id is not None:
            existing = self._session.scalar(
                select(BankTransactionModel).where(
                    BankTransactionModel.external_id == tx.external_id
                )
            )
            if existing is not None:
                if tx.id is None:
                    tx.id = existing.id
                BankTransactionMapper.to_model(tx, row=existing)
                self._session.flush()
                return BankTransactionMapper.to_entity(existing)
        row = BankTransactionMapper.to_model(tx)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)
        return BankTransactionMapper.to_entity(row)

    def save(self, tx: BankTransaction) -> BankTransaction:
        if tx.id is None:
            return self.upsert(tx)
        existing = self._session.get(BankTransactionModel, tx.id)
        if existing is None:
            row = BankTransactionMapper.to_model(tx)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return BankTransactionMapper.to_entity(row)
        BankTransactionMapper.to_model(tx, row=existing)
        self._session.flush()
        return BankTransactionMapper.to_entity(existing)


class FixedExpenseEntryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_open_within(self, *, since: date, until: date) -> list[FixedExpenseEntry]:
        rows = self._session.scalars(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.paid.is_(False),
                FixedExpenseEntryModel.due_date >= since,
                FixedExpenseEntryModel.due_date <= until,
            )
        ).all()
        return [FixedExpenseEntryMapper.to_entity(r) for r in rows]

    def find_by_id(self, entry_id: str) -> FixedExpenseEntry | None:
        row = self._session.get(FixedExpenseEntryModel, entry_id)
        return FixedExpenseEntryMapper.to_entity(row) if row else None

    def save(self, entry: FixedExpenseEntry) -> FixedExpenseEntry:
        if entry.id is None:
            row = FixedExpenseEntryMapper.to_model(entry)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return FixedExpenseEntryMapper.to_entity(row)
        existing = self._session.get(FixedExpenseEntryModel, entry.id)
        if existing is None:
            row = FixedExpenseEntryMapper.to_model(entry)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return FixedExpenseEntryMapper.to_entity(row)
        FixedExpenseEntryMapper.to_model(entry, row=existing)
        self._session.flush()
        return FixedExpenseEntryMapper.to_entity(existing)

    def list_for_reference_month(self, reference_month: str) -> list[FixedExpenseEntry]:
        rows = self._session.scalars(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.reference_month == reference_month
            )
        ).all()
        return [FixedExpenseEntryMapper.to_entity(r) for r in rows]

    def upsert_or_skip(self, entry: FixedExpenseEntry) -> tuple[FixedExpenseEntry, bool]:
        """Insert-or-skip by `(template_id, reference_month)` (partial UNIQUE).

        Returns `(entity, created_flag)`. When the row already exists,
        preserves all mutable columns including `paid` and `paid_at` (PRD
        §5.1.2: re-materialisation must not erase paid history).
        """
        if entry.template_id is None:
            row = FixedExpenseEntryMapper.to_model(entry)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return FixedExpenseEntryMapper.to_entity(row), True

        # Build values dict from the entity (mapper does the column mapping;
        # we replicate it explicitly to use SQLite's dialect-level INSERT).
        existing = self._session.scalar(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.template_id == entry.template_id,
                FixedExpenseEntryModel.reference_month == entry.reference_month,
            )
        )
        if existing is not None:
            return FixedExpenseEntryMapper.to_entity(existing), False

        from uuid import uuid4

        new_id = entry.id or str(uuid4())
        stmt = sqlite_insert(FixedExpenseEntryModel.__table__).values(
            id=new_id,
            template_id=entry.template_id,
            reference_month=entry.reference_month,
            description=entry.description,
            category=entry.category,
            due_date=entry.due_date,
            value=entry.value,
            paid=entry.paid,
            paid_at=entry.paid_at,
        )
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["template_id", "reference_month"],
            index_where=text("template_id IS NOT NULL"),
        )
        self._session.execute(stmt)
        self._session.flush()
        row = self._session.scalar(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.template_id == entry.template_id,
                FixedExpenseEntryModel.reference_month == entry.reference_month,
            )
        )
        if row is None:
            raise RuntimeError(
                "upsert_or_skip lost the row right after insert; did the entity have a clean id?"
            )
        return FixedExpenseEntryMapper.to_entity(row), True
