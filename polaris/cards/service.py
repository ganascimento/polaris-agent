from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from loguru import logger
from sqlalchemy.orm import Session

from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.exceptions import CardClosingDayAlreadySetError
from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.cards.domain.services.invoice_matcher import (
    Embedder,
    MatcherParsedLine,
    match_invoice_lines,
)
from polaris.cards.repository import (
    CreditCardPurchaseRepository,
    CreditCardRepository,
    InvoiceRepository,
)
from polaris.db.enums import InvoiceStatus
from polaris.expenses._embeddings import HashingEmbedder
from polaris.ingestion.parsers.invoice import (
    InvoiceParseResult,
    ParsedInvoiceHeader,
    ParsedInvoiceLine,
)


@dataclass
class InvoicePendingQuestion:
    kind: Literal["card_not_found", "card_ambiguous", "ambiguous_match", "missing_reference_month"]
    parsed_line: ParsedInvoiceLine | None = None
    candidates: list = field(default_factory=list)
    parse_header: ParsedInvoiceHeader | None = None


@dataclass
class InvoiceApplyResult:
    invoice: Invoice | None = None
    created_purchases: list[CreditCardPurchase] = field(default_factory=list)
    matched_purchases: list[CreditCardPurchase] = field(default_factory=list)
    created_lines: list[InvoiceLine] = field(default_factory=list)
    pending_questions: list[InvoicePendingQuestion] = field(default_factory=list)
    card_closing_day_set: bool = False


class CardsService:
    def __init__(
        self,
        session: Session,
        embedder: Embedder | None = None,
    ) -> None:
        self._session = session
        self._invoices = InvoiceRepository(session)
        self._cards = CreditCardRepository(session)
        self._purchases = CreditCardPurchaseRepository(session)
        self._embedder = embedder or HashingEmbedder()

    def close_due_invoices(self, today: date) -> list[Invoice]:
        invoices = self._invoices.list_draft_due_by(today)
        for invoice in invoices:
            invoice.close(today)
            self._invoices.save(invoice)
        return invoices

    def apply_invoice_parse(
        self,
        parse: InvoiceParseResult,
        *,
        ingestion_id: str,
        now: datetime | None = None,
        selected_card_id: str | None = None,
    ) -> InvoiceApplyResult:
        result = InvoiceApplyResult()
        _ = now or datetime.now(UTC)
        header = parse.header

        # 1. Resolve card
        if selected_card_id is not None:
            card = self._cards.find_by_id(selected_card_id)
            if card is None:
                result.pending_questions.append(
                    InvoicePendingQuestion(kind="card_not_found", parse_header=header)
                )
                logger.warning("apply_invoice: selected card not found id={}", selected_card_id)
                return result
        elif header.last_four_digits is None:
            result.pending_questions.append(
                InvoicePendingQuestion(kind="card_not_found", parse_header=header)
            )
            logger.warning("apply_invoice: card_not_found (no last_four_digits)")
            return result
        else:
            cards = self._cards.find_by_last_four(header.last_four_digits)
            if len(cards) == 0:
                result.pending_questions.append(
                    InvoicePendingQuestion(kind="card_not_found", parse_header=header)
                )
                logger.warning(
                    "apply_invoice: card_not_found last_four={}", header.last_four_digits
                )
                return result
            if len(cards) > 1:
                result.pending_questions.append(
                    InvoicePendingQuestion(
                        kind="card_ambiguous", candidates=cards, parse_header=header
                    )
                )
                logger.warning(
                    "apply_invoice: card_ambiguous last_four={} ({} cards)",
                    header.last_four_digits,
                    len(cards),
                )
                return result

            card = cards[0]
        assert card.id is not None

        # 2. Closing day backfill (best-effort: log + skip on conflict)
        if header.closing_date is not None:
            try:
                if card.set_closing_day(header.closing_date.day):
                    self._cards.save(card)
                    result.card_closing_day_set = True
                    logger.info(
                        "apply_invoice: populated card.closing_day={} for {}",
                        header.closing_date.day,
                        card.nickname,
                    )
            except CardClosingDayAlreadySetError as exc:
                logger.warning("apply_invoice: closing_day backfill skipped: {}", exc)

        # 3. Cannot persist invoice without a reference_month
        if header.reference_month is None:
            result.pending_questions.append(
                InvoicePendingQuestion(
                    kind="missing_reference_month", parse_header=header
                )
            )
            logger.warning("apply_invoice: missing reference_month, aborting")
            return result

        # 4. Persist invoice header (idempotent by (card_id, reference_month))
        invoice = self._invoices.upsert_invoice(
            Invoice(
                id=str(uuid4()),
                card_id=card.id,
                reference_month=header.reference_month,
                closing_date=header.closing_date or date.today(),
                due_date=header.due_date or date.today(),
                total_value=header.total_value or Decimal("0"),
                status=InvoiceStatus.draft,
                ingestion_id=ingestion_id,
                lines=[],
            )
        )
        result.invoice = invoice

        # 5. Match lines
        narrow_lines = [
            MatcherParsedLine(
                description=line.description,
                value=line.value,
                installment_current=line.installment_current,
                installments_total=line.installments_total,
                last_installment_month=line.last_installment_month,
                raw_description=line.raw_description,
            )
            for line in parse.lines
        ]
        existing = self._purchases.list_by_card(card.id)
        decisions = match_invoice_lines(
            parsed_lines=narrow_lines,
            reference_month=header.reference_month,
            card_id=card.id,
            existing_purchases=existing,
            embedder=self._embedder,
        )

        for decision, parsed_line in zip(decisions, parse.lines):
            if decision.action == "ambiguous":
                result.pending_questions.append(
                    InvoicePendingQuestion(
                        kind="ambiguous_match",
                        parsed_line=parsed_line,
                        candidates=decision.candidates,
                    )
                )
                logger.warning(
                    "apply_invoice: ambiguous_match desc={} top_sim={}",
                    parsed_line.description,
                    decision.similarity_score,
                )
                continue

            if decision.action == "create_purchase":
                purchase_date = date.fromisoformat(
                    decision.first_installment_month + "-01"
                )
                purchase_entity = CreditCardPurchase(
                    id=str(uuid4()),
                    card_id=card.id,
                    description=parsed_line.description,
                    purchase_date=purchase_date,
                    total_value=parsed_line.value * parsed_line.installments_total,
                    monthly_value=parsed_line.value,
                    installments_total=parsed_line.installments_total,
                    first_installment_month=decision.first_installment_month,
                    last_installment_month=parsed_line.last_installment_month,
                    subscription_subcategory=None,
                )
                purchase = self._purchases.upsert(purchase_entity)
                result.created_purchases.append(purchase)
            else:
                # match_purchase
                assert decision.existing_purchase is not None
                purchase = decision.existing_purchase
                if purchase.update_last_installment_month(parsed_line.last_installment_month):
                    purchase = self._purchases.save(purchase)
                else:
                    # No save needed; ensure persisted reference is returned.
                    purchase = self._purchases.save(purchase)
                result.matched_purchases.append(purchase)

            assert invoice.id is not None and purchase.id is not None
            line = self._invoices.upsert_line(
                InvoiceLine(
                    id=str(uuid4()),
                    invoice_id=invoice.id,
                    purchase_id=purchase.id,
                    installment_number=parsed_line.installment_current,
                    value=parsed_line.value,
                    raw_description=parsed_line.raw_description,
                )
            )
            result.created_lines.append(line)

        logger.info(
            "apply_invoice: card={} ref={} created={} matched={} lines={} pending={}",
            card.nickname,
            header.reference_month,
            len(result.created_purchases),
            len(result.matched_purchases),
            len(result.created_lines),
            len(result.pending_questions),
        )
        return result
