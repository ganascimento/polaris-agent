from datetime import date, datetime

from sqlalchemy import asc, desc, func, select, update
from sqlalchemy.orm import Session

from polaris.cards.domain.credit_card import CreditCard
from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.cards.mapper import (
    CreditCardMapper,
    CreditCardPurchaseMapper,
    InvoiceLineMapper,
    InvoiceMapper,
)
from polaris.infra.db.enums import InvoiceStatus, SubscriptionSubcategory
from polaris.infra.db.models.credit_card import CreditCardModel
from polaris.infra.db.models.credit_card_invoice import CreditCardInvoiceModel
from polaris.infra.db.models.credit_card_invoice_line import CreditCardInvoiceLineModel
from polaris.infra.db.models.credit_card_purchase import CreditCardPurchaseModel


class InvoiceRepository:
    def __init__(self, session: Session):
        self._session = session

    def list_draft_due_by(self, today: date) -> list[Invoice]:
        rows = self._session.scalars(
            select(CreditCardInvoiceModel)
            .where(CreditCardInvoiceModel.status == InvoiceStatus.draft)
            .where(CreditCardInvoiceModel.closing_date <= today)
            .order_by(CreditCardInvoiceModel.closing_date)
        ).all()
        return [InvoiceMapper.to_entity(row) for row in rows]

    def save(self, invoice: Invoice) -> Invoice:
        existing = self._session.get(CreditCardInvoiceModel, invoice.id)
        if existing is None:
            row = InvoiceMapper.to_model(invoice)
            self._session.add(row)
        else:
            InvoiceMapper.to_model(invoice, row=existing)
        self._session.flush()
        return invoice

    def find_by_card_and_month(self, card_id: str, reference_month: str) -> Invoice | None:
        row = self._session.scalar(
            select(CreditCardInvoiceModel).where(
                CreditCardInvoiceModel.card_id == card_id,
                CreditCardInvoiceModel.reference_month == reference_month,
            )
        )
        return InvoiceMapper.to_entity(row) if row else None

    def list_by_filter(
        self,
        *,
        card_id: str | None = None,
        reference_month: str | None = None,
        status: InvoiceStatus | None = None,
    ) -> list[Invoice]:
        conditions = []
        if card_id is not None:
            conditions.append(CreditCardInvoiceModel.card_id == card_id)
        if reference_month is not None:
            conditions.append(CreditCardInvoiceModel.reference_month == reference_month)
        if status is not None:
            conditions.append(CreditCardInvoiceModel.status == status)
        rows = self._session.scalars(
            select(CreditCardInvoiceModel)
            .where(*conditions)
            .order_by(desc(CreditCardInvoiceModel.reference_month), asc(CreditCardInvoiceModel.id))
        ).all()
        return [InvoiceMapper.to_entity(r) for r in rows]

    def list_drafts_due_between(self, date_from: date, date_to: date) -> list[Invoice]:
        rows = self._session.scalars(
            select(CreditCardInvoiceModel).where(
                CreditCardInvoiceModel.status == InvoiceStatus.draft,
                CreditCardInvoiceModel.due_date >= date_from,
                CreditCardInvoiceModel.due_date <= date_to,
            )
        ).all()
        return [InvoiceMapper.to_entity(r) for r in rows]

    def upsert_invoice(self, invoice: Invoice) -> Invoice:
        """Idempotent persist by `(card_id, reference_month)`.

        When the invoice already exists, mutable fields are updated but
        `status` is **never demoted from `closed` back to `draft`** — re-uploads
        of a closed invoice keep the closed status (PRD §5.1.5: closed invoices
        accept merge, not reopen).
        """
        existing = self._session.scalar(
            select(CreditCardInvoiceModel).where(
                CreditCardInvoiceModel.card_id == invoice.card_id,
                CreditCardInvoiceModel.reference_month == invoice.reference_month,
            )
        )
        if existing is None:
            row = InvoiceMapper.to_model(invoice)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return InvoiceMapper.to_entity(row)
        # Preserve closed status across re-uploads.
        if existing.status == InvoiceStatus.closed:
            invoice.status = InvoiceStatus.closed
        invoice.id = existing.id
        InvoiceMapper.to_model(invoice, row=existing)
        self._session.flush()
        return InvoiceMapper.to_entity(existing)

    def upsert_line(self, line: InvoiceLine) -> InvoiceLine:
        """Idempotent persist by `(invoice_id, purchase_id, installment_number)`."""
        existing = self._session.scalar(
            select(CreditCardInvoiceLineModel).where(
                CreditCardInvoiceLineModel.invoice_id == line.invoice_id,
                CreditCardInvoiceLineModel.purchase_id == line.purchase_id,
                CreditCardInvoiceLineModel.installment_number == line.installment_number,
            )
        )
        if existing is None:
            row = InvoiceLineMapper.to_model(line)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return InvoiceLineMapper.to_entity(row)
        line.id = existing.id
        InvoiceLineMapper.to_model(line, row=existing)
        self._session.flush()
        return InvoiceLineMapper.to_entity(existing)


class CreditCardRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_last_four(self, four: str) -> list[CreditCard]:
        rows = self._session.scalars(
            select(CreditCardModel).where(CreditCardModel.last_four_digits == four)
        ).all()
        return [CreditCardMapper.to_entity(r) for r in rows]

    def find_by_id(self, card_id: str) -> CreditCard | None:
        row = self._session.get(CreditCardModel, card_id)
        return CreditCardMapper.to_entity(row) if row else None

    def find_by_nickname(self, nickname: str) -> CreditCard | None:
        row = self._session.scalar(
            select(CreditCardModel).where(CreditCardModel.nickname == nickname)
        )
        return CreditCardMapper.to_entity(row) if row else None

    def list_all(self, *, include_inactive: bool = False) -> list[CreditCard]:
        stmt = select(CreditCardModel)
        if not include_inactive:
            stmt = stmt.where(CreditCardModel.active.is_(True))
        rows = self._session.scalars(stmt.order_by(asc(CreditCardModel.nickname))).all()
        return [CreditCardMapper.to_entity(r) for r in rows]

    def disable(self, card_id: str, *, now: datetime) -> CreditCard:
        _ = now
        self._session.execute(
            update(CreditCardModel).where(CreditCardModel.id == card_id).values(active=False)
        )
        self._session.flush()
        row = self._session.get(CreditCardModel, card_id)
        if row is None:
            raise LookupError(f"card not found: {card_id}")
        return CreditCardMapper.to_entity(row)

    def save(self, card: CreditCard) -> CreditCard:
        if card.id is None:
            return self.upsert(card)
        existing = self._session.get(CreditCardModel, card.id)
        if existing is None:
            row = CreditCardMapper.to_model(card)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return CreditCardMapper.to_entity(row)
        CreditCardMapper.to_model(card, row=existing)
        self._session.flush()
        return CreditCardMapper.to_entity(existing)

    def upsert(self, card: CreditCard) -> CreditCard:
        """Idempotent persist by `nickname`."""
        existing = self._session.scalar(
            select(CreditCardModel).where(CreditCardModel.nickname == card.nickname)
        )
        if existing is None:
            row = CreditCardMapper.to_model(card)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return CreditCardMapper.to_entity(row)
        if card.id is None:
            card.id = existing.id
        CreditCardMapper.to_model(card, row=existing)
        self._session.flush()
        return CreditCardMapper.to_entity(existing)


class CreditCardInvoiceLineRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_id(self, line_id: str) -> InvoiceLine | None:
        row = self._session.get(CreditCardInvoiceLineModel, line_id)
        return InvoiceLineMapper.to_entity(row) if row else None

    def list_by_purchase(self, purchase_id: str) -> list[InvoiceLine]:
        rows = self._session.scalars(
            select(CreditCardInvoiceLineModel)
            .where(CreditCardInvoiceLineModel.purchase_id == purchase_id)
            .order_by(asc(CreditCardInvoiceLineModel.installment_number))
        ).all()
        return [InvoiceLineMapper.to_entity(r) for r in rows]


class CreditCardPurchaseRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_id(self, purchase_id: str) -> CreditCardPurchase | None:
        row = self._session.get(CreditCardPurchaseModel, purchase_id)
        return CreditCardPurchaseMapper.to_entity(row) if row else None

    def set_subscription_subcategory(
        self,
        purchase_id: str,
        subcategory: SubscriptionSubcategory | None,
    ) -> None:
        self._session.execute(
            update(CreditCardPurchaseModel)
            .where(CreditCardPurchaseModel.id == purchase_id)
            .values(subscription_subcategory=subcategory)
        )
        self._session.flush()

    def update_category(self, purchase_id: str, new_category: str) -> None:
        self._session.execute(
            update(CreditCardPurchaseModel)
            .where(CreditCardPurchaseModel.id == purchase_id)
            .values(category=new_category)
        )
        self._session.flush()

    def list_by_card(self, card_id: str) -> list[CreditCardPurchase]:
        rows = self._session.scalars(
            select(CreditCardPurchaseModel).where(CreditCardPurchaseModel.card_id == card_id)
        ).all()
        return [CreditCardPurchaseMapper.to_entity(r) for r in rows]

    def list_active(
        self, *, card_id: str | None = None, current_month: str
    ) -> list[CreditCardPurchase]:
        conditions = [CreditCardPurchaseModel.last_installment_month >= current_month]
        if card_id is not None:
            conditions.append(CreditCardPurchaseModel.card_id == card_id)
        rows = self._session.scalars(
            select(CreditCardPurchaseModel)
            .where(*conditions)
            .order_by(
                asc(CreditCardPurchaseModel.last_installment_month),
                asc(CreditCardPurchaseModel.id),
            )
        ).all()
        return [CreditCardPurchaseMapper.to_entity(r) for r in rows]

    def find_by_description(self, card_id: str, description: str) -> list[CreditCardPurchase]:
        rows = self._session.scalars(
            select(CreditCardPurchaseModel).where(
                CreditCardPurchaseModel.card_id == card_id,
                func.lower(CreditCardPurchaseModel.description) == description.lower(),
            )
        ).all()
        return [CreditCardPurchaseMapper.to_entity(r) for r in rows]

    def list_by_card_and_installments(
        self, card_id: str, installments_total: int
    ) -> list[CreditCardPurchase]:
        rows = self._session.scalars(
            select(CreditCardPurchaseModel).where(
                CreditCardPurchaseModel.card_id == card_id,
                CreditCardPurchaseModel.installments_total == installments_total,
            )
        ).all()
        return [CreditCardPurchaseMapper.to_entity(r) for r in rows]

    def find_exact(
        self,
        card_id: str,
        description: str,
        installments_total: int,
        first_installment_month: str,
    ) -> CreditCardPurchase | None:
        row = self._session.scalar(
            select(CreditCardPurchaseModel).where(
                CreditCardPurchaseModel.card_id == card_id,
                func.lower(CreditCardPurchaseModel.description) == description.lower(),
                CreditCardPurchaseModel.installments_total == installments_total,
                CreditCardPurchaseModel.first_installment_month == first_installment_month,
            )
        )
        return CreditCardPurchaseMapper.to_entity(row) if row else None

    def upsert(self, purchase: CreditCardPurchase) -> CreditCardPurchase:
        """Idempotent persist by
        `(card_id, lower(description), installments_total, first_installment_month)`.

        Preserves an already-classified `category` across re-uploads: if the
        existing row has a non-default category, it overrides whatever the
        incoming `purchase` carries (which is typically the parser default
        `"other"`). The classifier (feature 29) replaces `"other"` with a real
        value; re-running ingestion must not undo that.
        """
        existing = self._session.scalar(
            select(CreditCardPurchaseModel).where(
                CreditCardPurchaseModel.card_id == purchase.card_id,
                func.lower(CreditCardPurchaseModel.description) == purchase.description.lower(),
                CreditCardPurchaseModel.installments_total == purchase.installments_total,
                CreditCardPurchaseModel.first_installment_month == purchase.first_installment_month,
            )
        )
        if existing is None:
            row = CreditCardPurchaseMapper.to_model(purchase)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return CreditCardPurchaseMapper.to_entity(row)
        if purchase.id is None:
            purchase.id = existing.id
        if existing.category != "other":
            purchase.category = existing.category
        CreditCardPurchaseMapper.to_model(purchase, row=existing)
        self._session.flush()
        return CreditCardPurchaseMapper.to_entity(existing)

    def save(self, purchase: CreditCardPurchase) -> CreditCardPurchase:
        if purchase.id is None:
            return self.upsert(purchase)
        existing = self._session.get(CreditCardPurchaseModel, purchase.id)
        if existing is None:
            row = CreditCardPurchaseMapper.to_model(purchase)
            self._session.add(row)
            self._session.flush()
            self._session.refresh(row)
            return CreditCardPurchaseMapper.to_entity(row)
        CreditCardPurchaseMapper.to_model(purchase, row=existing)
        self._session.flush()
        return CreditCardPurchaseMapper.to_entity(existing)
