from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from loguru import logger
from sqlalchemy.orm import Session

from polaris.cards.domain.credit_card import CreditCard
from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.exceptions import (
    AmbiguousCardError,
    AmbiguousPurchaseError,
    CardAlreadyDisabledError,
    CardClosingDayAlreadySetError,
    CardNotFoundError,
    InvalidCreditCardError,
    InvoiceNotFoundError,
    PurchaseNotFoundError,
)
from polaris.cards.domain.invoice import Invoice, InvoiceLine
from polaris.cards.domain.services.invoice_matcher import (
    Embedder,
    MatcherParsedLine,
    match_invoice_lines,
)
from polaris.cards.repository import (
    CreditCardInvoiceLineRepository,
    CreditCardPurchaseRepository,
    CreditCardRepository,
    InvoiceRepository,
)
from polaris.db.enums import CreditCardBrand, InvoiceStatus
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

    # ------------------------------------------------------------------
    # Tools API (feature 35)
    # ------------------------------------------------------------------

    def list_cards(self, *, include_inactive: bool = False) -> list[CreditCard]:
        return self._cards.list_all(include_inactive=include_inactive)

    def add_card(
        self,
        *,
        nickname: str,
        last_four_digits: str | None,
        brand: CreditCardBrand | str,
        closing_day: int | None = None,
    ) -> CreditCard:
        if self._cards.find_by_nickname(nickname) is not None:
            raise InvalidCreditCardError(f"card with nickname {nickname!r} already exists")
        if last_four_digits is not None:
            existing = self._cards.find_by_last_four(last_four_digits)
            if existing:
                raise InvalidCreditCardError(
                    f"card with last_four_digits {last_four_digits!r} already exists"
                )
        brand_enum = brand if isinstance(brand, CreditCardBrand) else CreditCardBrand(brand)
        card = CreditCard(
            id=str(uuid4()),
            nickname=nickname,
            last_four_digits=last_four_digits,
            brand=brand_enum,
            closing_day=closing_day,
            active=True,
        )
        return self._cards.save(card)

    def resolve_card(
        self,
        *,
        card_id: str | None = None,
        nickname: str | None = None,
        last_four_digits: str | None = None,
    ) -> CreditCard:
        if card_id is not None:
            card = self._cards.find_by_id(card_id)
            if card is None:
                raise CardNotFoundError(f"card {card_id!r} not found")
            return card
        if nickname is not None:
            card = self._cards.find_by_nickname(nickname)
            if card is None:
                raise CardNotFoundError(f"card {nickname!r} not found")
            return card
        if last_four_digits is not None:
            matches = self._cards.find_by_last_four(last_four_digits)
            if len(matches) == 0:
                raise CardNotFoundError(
                    f"card with last_four_digits {last_four_digits!r} not found"
                )
            if len(matches) > 1:
                raise AmbiguousCardError(matches)
            return matches[0]
        raise ValueError("must provide card_id, nickname, or last_four_digits")

    def disable_card(
        self,
        *,
        card_id: str | None = None,
        nickname: str | None = None,
        confirmed: bool,
        now: datetime,
    ) -> CreditCard:
        if not confirmed:
            raise PermissionError("disable_card requires confirmation")
        card = self.resolve_card(card_id=card_id, nickname=nickname)
        if not card.active:
            raise CardAlreadyDisabledError(f"card {card.nickname!r} is already disabled")
        assert card.id is not None
        return self._cards.disable(card.id, now=now)

    def list_invoices(
        self,
        *,
        card_id: str | None = None,
        nickname: str | None = None,
        reference_month: str | None = None,
        status: InvoiceStatus | None = None,
    ) -> list[Invoice]:
        resolved_id = card_id
        if resolved_id is None and nickname is not None:
            card = self.resolve_card(nickname=nickname)
            resolved_id = card.id
        return self._invoices.list_by_filter(
            card_id=resolved_id,
            reference_month=reference_month,
            status=status,
        )

    def list_active_purchases(
        self,
        *,
        card_id: str | None = None,
        nickname: str | None = None,
        today: date,
    ) -> list[CreditCardPurchase]:
        resolved_id = card_id
        if resolved_id is None and nickname is not None:
            card = self.resolve_card(nickname=nickname)
            resolved_id = card.id
        current_month = today.strftime("%Y-%m")
        return self._purchases.list_active(card_id=resolved_id, current_month=current_month)

    def get_purchase_history(
        self,
        *,
        purchase_id: str | None = None,
        description: str | None = None,
        card_id: str | None = None,
        nickname: str | None = None,
    ) -> tuple[CreditCardPurchase, list[InvoiceLine]]:
        purchase: CreditCardPurchase | None
        if purchase_id is not None:
            purchase = self._purchases.find_by_id(purchase_id)
            if purchase is None:
                raise PurchaseNotFoundError(f"purchase {purchase_id!r} not found")
        else:
            assert description is not None
            resolved_card = card_id
            if resolved_card is None and nickname is not None:
                resolved_card = self.resolve_card(nickname=nickname).id
            if resolved_card is None:
                raise ValueError("description requires card_id or nickname")
            matches = self._purchases.find_by_description(resolved_card, description)
            if not matches:
                raise PurchaseNotFoundError(
                    f"no purchase matching {description!r} on card {resolved_card!r}"
                )
            if len(matches) > 1:
                raise AmbiguousPurchaseError(matches)
            purchase = matches[0]
        assert purchase.id is not None
        line_repo = CreditCardInvoiceLineRepository(self._session)
        lines = line_repo.list_by_purchase(purchase.id)
        return purchase, lines

    def get_invoice_total(
        self,
        *,
        card_id: str | None = None,
        nickname: str | None = None,
        reference_month: str | None = None,
        today: date,
    ) -> Invoice:
        ref = reference_month or today.strftime("%Y-%m")
        if card_id is None and nickname is None:
            actives = self._cards.list_all(include_inactive=False)
            if len(actives) == 0:
                raise CardNotFoundError("no active card")
            if len(actives) > 1:
                raise AmbiguousCardError(actives)
            card = actives[0]
        else:
            card = self.resolve_card(card_id=card_id, nickname=nickname)
        assert card.id is not None
        invoice = self._invoices.find_by_card_and_month(card.id, ref)
        if invoice is None:
            raise InvoiceNotFoundError(f"no invoice for card {card.nickname!r} in {ref}")
        return invoice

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
                InvoicePendingQuestion(kind="missing_reference_month", parse_header=header)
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

        for decision, parsed_line in zip(decisions, parse.lines, strict=True):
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
                purchase_date = date.fromisoformat(decision.first_installment_month + "-01")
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
