import unicodedata
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import asc, desc, func, select, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from polaris.db.enums import SubscriptionSubcategory, TransactionCategory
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


def _fold(s: str) -> str:
    """Lowercase + strip diacritics for accent-insensitive matching.
    SQLite has no native unaccent; we fetch a wider set and filter in Python."""
    nfd = unicodedata.normalize("NFD", s)
    return "".join(c for c in nfd if not unicodedata.combining(c)).lower()


_INCOME_CATEGORY = TransactionCategory.income.value


def _exclude_income(conditions: list, category: str | None) -> list:
    """Append a defensive `category != "income"` filter when the caller did
    not pin a specific category. Income is valid in `bank_transaction` (salary
    deposits) but never in `fixed_expense_entry`; this guards against legacy
    rows or any path that bypasses the schema-level guards."""
    if category is None:
        conditions.append(FixedExpenseEntryModel.category != _INCOME_CATEGORY)
    return conditions


class FixedExpenseTemplateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_active(self) -> list[FixedExpenseTemplate]:
        rows = self._session.scalars(
            select(FixedExpenseTemplateModel).where(FixedExpenseTemplateModel.active.is_(True))
        ).all()
        return [FixedExpenseTemplateMapper.to_entity(r) for r in rows]

    def list_with_commitments(self, *, active_only: bool = True) -> list[FixedExpenseTemplate]:
        conditions = [FixedExpenseTemplateModel.commitment_id.is_not(None)]
        if active_only:
            conditions.append(FixedExpenseTemplateModel.active.is_(True))
        rows = self._session.scalars(select(FixedExpenseTemplateModel).where(*conditions)).all()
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

    def find_active_by_description(self, description: str) -> FixedExpenseTemplate | None:
        row = self._session.scalar(
            select(FixedExpenseTemplateModel).where(
                func.lower(FixedExpenseTemplateModel.description) == description.lower(),
                FixedExpenseTemplateModel.active.is_(True),
            )
        )
        return FixedExpenseTemplateMapper.to_entity(row) if row else None

    def find_active_by_description_like(self, description: str) -> list[FixedExpenseTemplate]:
        needle = _fold(description)
        rows = self._session.scalars(
            select(FixedExpenseTemplateModel).where(
                FixedExpenseTemplateModel.active.is_(True),
            )
        ).all()
        return [
            FixedExpenseTemplateMapper.to_entity(r)
            for r in rows
            if needle in _fold(r.description)
        ]

    def update_fields(
        self,
        template_id: str,
        *,
        default_value: Decimal | None = None,
        due_day: int | None = None,
        category: str | None = None,
    ) -> FixedExpenseTemplate:
        values: dict = {}
        if default_value is not None:
            values["default_value"] = default_value
        if due_day is not None:
            values["due_day"] = due_day
        if category is not None:
            values["category"] = category
        if values:
            self._session.execute(
                update(FixedExpenseTemplateModel)
                .where(FixedExpenseTemplateModel.id == template_id)
                .values(**values)
            )
            self._session.flush()
        row = self._session.get(FixedExpenseTemplateModel, template_id)
        if row is None:
            raise LookupError(f"template not found: {template_id}")
        return FixedExpenseTemplateMapper.to_entity(row)

    def disable(self, template_id: str, *, now: datetime) -> FixedExpenseTemplate:
        self._session.execute(
            update(FixedExpenseTemplateModel)
            .where(FixedExpenseTemplateModel.id == template_id)
            .values(active=False, disabled_at=now)
        )
        self._session.flush()
        row = self._session.get(FixedExpenseTemplateModel, template_id)
        if row is None:
            raise LookupError(f"template not found: {template_id}")
        return FixedExpenseTemplateMapper.to_entity(row)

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

    def find_by_id(self, transaction_id: str) -> BankTransaction | None:
        row = self._session.get(BankTransactionModel, transaction_id)
        return BankTransactionMapper.to_entity(row) if row else None

    def query(
        self,
        *,
        date_from: date,
        date_to: date,
        category: str | None = None,
        min_value: Decimal | None = None,
        max_value: Decimal | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[BankTransaction], int]:
        from datetime import datetime as _dt
        from datetime import time as _time

        start = _dt.combine(date_from, _time.min)
        end = _dt.combine(date_to, _time.max)

        conditions = [
            BankTransactionModel.occurred_at >= start,
            BankTransactionModel.occurred_at <= end,
        ]
        if category is not None:
            conditions.append(BankTransactionModel.category == category)
        if min_value is not None:
            conditions.append(func.abs(BankTransactionModel.value) >= min_value)
        if max_value is not None:
            conditions.append(func.abs(BankTransactionModel.value) <= max_value)

        total = (
            self._session.scalar(
                select(func.count()).select_from(BankTransactionModel).where(*conditions)
            )
            or 0
        )

        rows = self._session.scalars(
            select(BankTransactionModel)
            .where(*conditions)
            .order_by(desc(BankTransactionModel.occurred_at), asc(BankTransactionModel.id))
            .limit(limit)
            .offset(offset)
        ).all()
        return [BankTransactionMapper.to_entity(r) for r in rows], int(total)

    def aggregate_by_category(self, *, date_from: date, date_to: date) -> dict[str, Decimal]:
        from datetime import datetime as _dt
        from datetime import time as _time

        start = _dt.combine(date_from, _time.min)
        end = _dt.combine(date_to, _time.max)

        rows = self._session.execute(
            select(
                BankTransactionModel.category,
                func.sum(func.abs(BankTransactionModel.value)),
            )
            .where(
                BankTransactionModel.occurred_at >= start,
                BankTransactionModel.occurred_at <= end,
                BankTransactionModel.value < 0,
            )
            .group_by(BankTransactionModel.category)
        ).all()
        return {category: Decimal(total) for category, total in rows if total is not None}

    def update_category(self, transaction_id: str, new_category: str) -> None:
        self._session.execute(
            update(BankTransactionModel)
            .where(BankTransactionModel.id == transaction_id)
            .values(category=new_category)
        )
        self._session.flush()

    def total_balance_until(self, date_until: date) -> Decimal:
        from datetime import datetime as _dt
        from datetime import time as _time

        end = _dt.combine(date_until, _time.max)
        total = self._session.scalar(
            select(func.sum(BankTransactionModel.value)).where(
                BankTransactionModel.occurred_at <= end
            )
        )
        return Decimal(total) if total is not None else Decimal("0")

    def aggregate_outflows_by_month_and_category(
        self, reference_months: list[str]
    ) -> dict[str, dict[str, Decimal]]:
        if not reference_months:
            return {}
        from datetime import datetime as _dt
        from datetime import time as _time

        from polaris.forecasts._helpers import first_day_of_month, last_day_of_month

        out: dict[str, dict[str, Decimal]] = {}
        for ref in reference_months:
            df = first_day_of_month(ref)
            dt = last_day_of_month(ref)
            start = _dt.combine(df, _time.min)
            end = _dt.combine(dt, _time.max)
            rows = self._session.execute(
                select(
                    BankTransactionModel.category,
                    func.sum(func.abs(BankTransactionModel.value)),
                )
                .where(
                    BankTransactionModel.occurred_at >= start,
                    BankTransactionModel.occurred_at <= end,
                    BankTransactionModel.value < 0,
                )
                .group_by(BankTransactionModel.category)
            ).all()
            out[ref] = {category: Decimal(total) for category, total in rows if total is not None}
        return out

    def aggregate_inflows_by_month(self, reference_months: list[str]) -> dict[str, Decimal]:
        if not reference_months:
            return {}
        from datetime import datetime as _dt
        from datetime import time as _time

        from polaris.forecasts._helpers import first_day_of_month, last_day_of_month

        out: dict[str, Decimal] = {}
        for ref in reference_months:
            df = first_day_of_month(ref)
            dt = last_day_of_month(ref)
            start = _dt.combine(df, _time.min)
            end = _dt.combine(dt, _time.max)
            total = self._session.scalar(
                select(func.sum(BankTransactionModel.value)).where(
                    BankTransactionModel.occurred_at >= start,
                    BankTransactionModel.occurred_at <= end,
                    BankTransactionModel.value > 0,
                )
            )
            out[ref] = Decimal(total) if total is not None else Decimal("0")
        return out

    def outflows_after_day_in_month(self, reference_month: str, *, day: int = 20) -> Decimal:
        from datetime import datetime as _dt
        from datetime import time as _time

        from sqlalchemy import Integer

        from polaris.forecasts._helpers import first_day_of_month, last_day_of_month

        df = first_day_of_month(reference_month)
        dt = last_day_of_month(reference_month)
        start = _dt.combine(df, _time.min)
        end = _dt.combine(dt, _time.max)

        total = self._session.scalar(
            select(func.sum(func.abs(BankTransactionModel.value))).where(
                BankTransactionModel.occurred_at >= start,
                BankTransactionModel.occurred_at <= end,
                BankTransactionModel.value < 0,
                func.cast(func.strftime("%d", BankTransactionModel.occurred_at), Integer) > day,
            )
        )
        return Decimal(total) if total is not None else Decimal("0")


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

    def find_unpaid_in_month(
        self,
        reference_month: str,
        *,
        due_from: date | None = None,
        due_to: date | None = None,
    ) -> list[FixedExpenseEntry]:
        conditions = [
            FixedExpenseEntryModel.reference_month == reference_month,
            FixedExpenseEntryModel.paid.is_(False),
        ]
        if due_from is not None:
            conditions.append(FixedExpenseEntryModel.due_date >= due_from)
        if due_to is not None:
            conditions.append(FixedExpenseEntryModel.due_date <= due_to)
        _exclude_income(conditions, category=None)
        rows = self._session.scalars(
            select(FixedExpenseEntryModel)
            .where(*conditions)
            .order_by(asc(FixedExpenseEntryModel.due_date), asc(FixedExpenseEntryModel.id))
        ).all()
        return [FixedExpenseEntryMapper.to_entity(r) for r in rows]

    def list_by_month(
        self,
        reference_month: str,
        *,
        paid: bool | None = None,
        category: str | None = None,
    ) -> list[FixedExpenseEntry]:
        conditions = [FixedExpenseEntryModel.reference_month == reference_month]
        if paid is not None:
            conditions.append(FixedExpenseEntryModel.paid.is_(paid))
        if category is not None:
            conditions.append(FixedExpenseEntryModel.category == category)
        _exclude_income(conditions, category=category)
        rows = self._session.scalars(
            select(FixedExpenseEntryModel)
            .where(*conditions)
            .order_by(asc(FixedExpenseEntryModel.due_date), asc(FixedExpenseEntryModel.id))
        ).all()
        return [FixedExpenseEntryMapper.to_entity(r) for r in rows]

    def find_open_by_description(
        self, description: str, reference_month: str
    ) -> list[FixedExpenseEntry]:
        needle = _fold(description)
        rows = self._session.scalars(
            select(FixedExpenseEntryModel)
            .where(
                FixedExpenseEntryModel.reference_month == reference_month,
                FixedExpenseEntryModel.paid.is_(False),
                FixedExpenseEntryModel.category != _INCOME_CATEGORY,
            )
            .order_by(asc(FixedExpenseEntryModel.due_date), asc(FixedExpenseEntryModel.id))
        ).all()
        return [
            FixedExpenseEntryMapper.to_entity(r)
            for r in rows
            if needle in _fold(r.description)
        ]

    def find_in_month_by_description(
        self, description: str, reference_month: str
    ) -> list[FixedExpenseEntry]:
        needle = _fold(description)
        rows = self._session.scalars(
            select(FixedExpenseEntryModel)
            .where(
                FixedExpenseEntryModel.reference_month == reference_month,
                FixedExpenseEntryModel.category != _INCOME_CATEGORY,
            )
            .order_by(asc(FixedExpenseEntryModel.due_date), asc(FixedExpenseEntryModel.id))
        ).all()
        return [
            FixedExpenseEntryMapper.to_entity(r)
            for r in rows
            if needle in _fold(r.description)
        ]

    def find_in_range_by_description(
        self, description: str, *, since_month: str, until_month: str
    ) -> list[FixedExpenseEntry]:
        needle = _fold(description)
        rows = self._session.scalars(
            select(FixedExpenseEntryModel)
            .where(
                FixedExpenseEntryModel.reference_month >= since_month,
                FixedExpenseEntryModel.reference_month <= until_month,
                FixedExpenseEntryModel.category != _INCOME_CATEGORY,
            )
            .order_by(
                asc(FixedExpenseEntryModel.reference_month),
                asc(FixedExpenseEntryModel.due_date),
                asc(FixedExpenseEntryModel.id),
            )
        ).all()
        return [
            FixedExpenseEntryMapper.to_entity(r)
            for r in rows
            if needle in _fold(r.description)
        ]

    def delete(self, entry_id: str) -> None:
        row = self._session.get(FixedExpenseEntryModel, entry_id)
        if row is None:
            return
        self._session.delete(row)
        self._session.flush()

    def delete_unpaid_by_template(self, template_id: str) -> int:
        """Hard-delete every unpaid entry of the template, regardless of month.
        Paid entries remain as historical truth. Returns rows removed."""
        rows = self._session.scalars(
            select(FixedExpenseEntryModel).where(
                FixedExpenseEntryModel.template_id == template_id,
                FixedExpenseEntryModel.paid.is_(False),
            )
        ).all()
        for r in rows:
            self._session.delete(r)
        if rows:
            self._session.flush()
        return len(rows)

    def find_by_template_recent(
        self, template_id: str, *, months_back: int
    ) -> list[FixedExpenseEntry]:
        rows = self._session.scalars(
            select(FixedExpenseEntryModel)
            .where(FixedExpenseEntryModel.template_id == template_id)
            .order_by(desc(FixedExpenseEntryModel.reference_month))
            .limit(months_back)
        ).all()
        return [FixedExpenseEntryMapper.to_entity(r) for r in rows]

    def update_value(self, entry_id: str, value: Decimal) -> None:
        self._session.execute(
            update(FixedExpenseEntryModel)
            .where(FixedExpenseEntryModel.id == entry_id)
            .values(value=value)
        )
        self._session.flush()

    def mark_paid(self, entry_id: str, *, paid_at: datetime) -> None:
        self._session.execute(
            update(FixedExpenseEntryModel)
            .where(FixedExpenseEntryModel.id == entry_id)
            .values(paid=True, paid_at=paid_at)
        )
        self._session.flush()

    def update_category(self, entry_id: str, new_category: str) -> None:
        self._session.execute(
            update(FixedExpenseEntryModel)
            .where(FixedExpenseEntryModel.id == entry_id)
            .values(category=new_category)
        )
        self._session.flush()

    def update_category_for_entries_from(
        self,
        template_id: str,
        *,
        from_month: str,
        new_category: str,
    ) -> int:
        result = self._session.execute(
            update(FixedExpenseEntryModel)
            .where(
                FixedExpenseEntryModel.template_id == template_id,
                FixedExpenseEntryModel.reference_month >= from_month,
            )
            .values(category=new_category)
        )
        self._session.flush()
        return int(result.rowcount or 0)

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
