"""Telegram callback-query handler for the upload flow.

Decodes the inline button click, looks up the matching `state_payload`
(persisted by `file_handler`), and dispatches to one of the resolvers below:

- `_confirm_classification` — runs the chosen parser + apply_* and either
  commits or surfaces pending questions.
- `_resolve_pending` — handles the resolution of a pending_question
  (user picked a card / candidate / "create new").
- `_cancel` — resets to idle.

The PTB entry point is `handle_callback`; it is async per PTB v20+.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from loguru import logger
from sqlalchemy.orm import Session
from telegram import Update
from telegram.ext import ContextTypes

from polaris.bot.handlers._messages import (
    ALREADY_PROCESSED,
    CANCELED,
    CARD_AMBIGUOUS_TEMPLATE,
    CARD_NOT_FOUND_TEMPLATE,
    DELTA_AMBIGUOUS_MATCH_TEMPLATE,
    INVOICE_AMBIGUOUS_MATCH_TEMPLATE,
    REGISTER_NEW_CARD_PLACEHOLDER,
    SESSION_EXPIRED,
    STATEMENT_AMBIGUOUS_MATCH_TEMPLATE,
    SUMMARY_INVOICE_TEMPLATE,
    SUMMARY_SPREADSHEET_TEMPLATE,
    SUMMARY_STATEMENT_TEMPLATE,
)
from polaris.bot.handlers._payload import (
    encode_pending_state,
    parse_callback_data,
)
from polaris.bot.handlers.inline_keyboard import (
    select_card_keyboard,
    select_match_keyboard,
    select_no_match_keyboard,
)
from polaris.cards.domain.credit_card_purchase import CreditCardPurchase
from polaris.cards.domain.invoice import InvoiceLine
from polaris.cards.repository import (
    CreditCardPurchaseRepository,
    CreditCardRepository,
    InvoiceRepository,
)
from polaris.cards.service import CardsService
from polaris.conversation import is_expired, reset_to_idle, set_state
from polaris.db import engine as _engine_module
from polaris.db.enums import ConversationState
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.repository import (
    BankTransactionRepository,
    FixedExpenseEntryRepository,
    FixedExpenseTemplateRepository,
)
from polaris.expenses.service import ExpensesService
from polaris.ingestion.parsers.invoice import parse_invoice
from polaris.ingestion.parsers.spreadsheet import (
    parse_spreadsheet,
)
from polaris.ingestion.parsers.statement import (
    parse_statement,
)

# ── helpers ──────────────────────────────────────────────────────────────


def _format_value(value: Decimal) -> str:
    return f"{abs(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _summary_for_spreadsheet(result) -> str:
    return SUMMARY_SPREADSHEET_TEMPLATE.format(
        created=len(result.created),
        updated=len(result.updated),
        disabled=len(result.disabled),
        unchanged=len(result.unchanged),
    )


def _summary_for_invoice(result) -> str:
    return SUMMARY_INVOICE_TEMPLATE.format(
        purchases_created=len(result.created_purchases),
        purchases_matched=len(result.matched_purchases),
        lines=len(result.created_lines),
    )


def _summary_for_statement(result) -> str:
    return SUMMARY_STATEMENT_TEMPLATE.format(
        created=len(result.created_transactions),
        updated=len(result.updated_transactions),
        duplicates=result.duplicates,
        paid=len(result.entries_marked_paid),
    )


def _record_ingestion(
    session: Session,
    *,
    persisted_path: str,
    parsed_count: int,
    flagged_count: int,
) -> str:
    """Wraps `IngestionLogService.record(...)` from feature 26.

    Returns the inserted log id so downstream services can reference it via
    `ingestion_id` foreign keys.
    """
    from polaris.ingestion.audit import IngestionLogService

    log = IngestionLogService(session).record(
        uploaded_file_ref=persisted_path,
        parsed_count=parsed_count,
        flagged_count=flagged_count,
    )
    return log.id


def _summarise_invoice_pending(pending) -> str | None:
    """Return a human-readable header for an invoice pending question."""
    if pending.kind == "card_not_found":
        last_four = (
            pending.parse_header.last_four_digits
            if pending.parse_header is not None
            else "?"
        )
        return CARD_NOT_FOUND_TEMPLATE.format(last_four=last_four)
    if pending.kind == "card_ambiguous":
        last_four = (
            pending.parse_header.last_four_digits
            if pending.parse_header is not None
            else "?"
        )
        return CARD_AMBIGUOUS_TEMPLATE.format(last_four=last_four)
    if pending.kind == "ambiguous_match":
        line = pending.parsed_line
        if line is None:
            return None
        return INVOICE_AMBIGUOUS_MATCH_TEMPLATE.format(
            description=line.description, value=_format_value(line.value)
        )
    return None


# ── confirm + cancel ─────────────────────────────────────────────────────


def confirm_classification(
    session: Session,
    *,
    telegram_user_id: int,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> tuple[str, list[dict[str, Any]] | None]:
    """Run the parser and apply_* for the chosen category.

    Returns `(reply_text, pending_descriptions_or_none)`. When pending is not
    None, the caller is responsible for emitting an inline keyboard for the
    first pending entry; when None, the operation finished and `state` was
    reset to idle.
    """
    extra = payload.get("extra", {})
    category = extra.get("category")
    persisted_path = Path(extra["path"])
    original_name = extra.get("original_name")
    mime_type = extra.get("mime_type")

    if category == "fixed_expenses_spreadsheet":
        return _confirm_spreadsheet(
            session,
            telegram_user_id=telegram_user_id,
            payload=payload,
            persisted_path=persisted_path,
            original_name=original_name,
            now=now,
        )
    if category == "credit_card_invoice":
        return _confirm_invoice(
            session,
            telegram_user_id=telegram_user_id,
            payload=payload,
            persisted_path=persisted_path,
            original_name=original_name,
            now=now,
        )
    if category == "bank_statement":
        return _confirm_statement(
            session,
            telegram_user_id=telegram_user_id,
            payload=payload,
            persisted_path=persisted_path,
            original_name=original_name,
            mime_type=mime_type,
            now=now,
        )
    raise ValueError(f"unknown category in payload: {category!r}")


def _confirm_spreadsheet(
    session: Session,
    *,
    telegram_user_id: int,
    payload: dict[str, Any],
    persisted_path: Path,
    original_name: str | None,
    now: datetime | None,
) -> tuple[str, list[dict[str, Any]] | None]:
    parse_result = parse_spreadsheet(
        path=persisted_path, original_name=original_name, session=session
    )
    ingestion_id = _record_ingestion(
        session,
        persisted_path=str(persisted_path),
        parsed_count=len(parse_result.rows),
        flagged_count=len(parse_result.flagged),
    )
    service = ExpensesService(session)
    apply_result = service.apply_spreadsheet_delta(
        parse_result, ingestion_id=ingestion_id, now=now
    )
    if not apply_result.pending_questions:
        reset_to_idle(session, telegram_user_id, now=now)
        return _summary_for_spreadsheet(apply_result), None

    pending = apply_result.pending_questions[0]
    candidates = [
        {"id": c.id, "label": c.description} for c in pending.candidates
    ]
    extra = {
        **payload.get("extra", {}),
        "pending_kind": "delta_ambiguous",
        "candidates": candidates,
        "parsed_row": {
            "description": pending.parsed_row.description,
            "due_day": pending.parsed_row.due_day,
            "value": str(pending.parsed_row.value),
        },
    }
    next_payload = encode_pending_state(
        kind="upload",
        step="awaiting_resolve",
        token=payload["token"],
        extra=extra,
    )
    set_state(
        session,
        telegram_user_id,
        state=ConversationState.awaiting_confirmation,
        payload=next_payload,
        now=now,
    )
    header = DELTA_AMBIGUOUS_MATCH_TEMPLATE.format(
        description=pending.parsed_row.description,
        value=_format_value(pending.parsed_row.value),
    )
    return header, candidates


def _confirm_invoice(
    session: Session,
    *,
    telegram_user_id: int,
    payload: dict[str, Any],
    persisted_path: Path,
    original_name: str | None,
    now: datetime | None,
) -> tuple[str, list[dict[str, Any]] | None]:
    parse_result = parse_invoice(
        path=persisted_path, original_name=original_name, session=session
    )
    ingestion_id = _record_ingestion(
        session,
        persisted_path=str(persisted_path),
        parsed_count=len(parse_result.lines),
        flagged_count=len(parse_result.flagged),
    )
    service = CardsService(session)
    apply_result = service.apply_invoice_parse(
        parse_result, ingestion_id=ingestion_id, now=now
    )
    if not apply_result.pending_questions:
        reset_to_idle(session, telegram_user_id, now=now)
        return _summary_for_invoice(apply_result), None

    pending = apply_result.pending_questions[0]
    if pending.kind in {"card_not_found", "card_ambiguous"}:
        cards = (
            pending.candidates
            if pending.kind == "card_ambiguous"
            else CreditCardRepository(session).find_by_last_four(
                pending.parse_header.last_four_digits or ""
            )
        )
        candidates = [
            {"id": c.id, "label": c.nickname} for c in cards if c.id is not None
        ]
        extra = {
            **payload.get("extra", {}),
            "pending_kind": "card_resolution",
            "ingestion_id": ingestion_id,
            "candidates": candidates,
        }
        next_payload = encode_pending_state(
            kind="upload",
            step="awaiting_resolve",
            token=payload["token"],
            extra=extra,
        )
        set_state(
            session,
            telegram_user_id,
            state=ConversationState.awaiting_confirmation,
            payload=next_payload,
            now=now,
        )
        return _summarise_invoice_pending(pending) or "?", candidates

    # ambiguous_match — pick a purchase to associate the line with
    line = pending.parsed_line
    candidates = [
        {"id": c.id, "label": c.description} for c in pending.candidates
    ]
    invoice_id = apply_result.invoice.id if apply_result.invoice else None
    extra = {
        **payload.get("extra", {}),
        "pending_kind": "invoice_ambiguous",
        "ingestion_id": ingestion_id,
        "candidates": candidates,
        "parsed_line": {
            "description": line.description,
            "value": str(line.value),
            "installment_current": line.installment_current,
            "installments_total": line.installments_total,
            "last_installment_month": line.last_installment_month,
            "raw_description": line.raw_description,
        },
        "invoice_id": invoice_id,
    }
    next_payload = encode_pending_state(
        kind="upload",
        step="awaiting_resolve",
        token=payload["token"],
        extra=extra,
    )
    set_state(
        session,
        telegram_user_id,
        state=ConversationState.awaiting_confirmation,
        payload=next_payload,
        now=now,
    )
    header = INVOICE_AMBIGUOUS_MATCH_TEMPLATE.format(
        description=line.description, value=_format_value(line.value)
    )
    return header, candidates


def _confirm_statement(
    session: Session,
    *,
    telegram_user_id: int,
    payload: dict[str, Any],
    persisted_path: Path,
    original_name: str | None,
    mime_type: str | None,
    now: datetime | None,
) -> tuple[str, list[dict[str, Any]] | None]:
    parse_result = parse_statement(
        path=persisted_path,
        mime_type=mime_type,
        original_name=original_name,
        session=session,
    )
    ingestion_id = _record_ingestion(
        session,
        persisted_path=str(persisted_path),
        parsed_count=len(parse_result.transactions),
        flagged_count=len(parse_result.flagged),
    )
    service = ExpensesService(session)
    apply_result = service.apply_statement_parse(
        parse_result, ingestion_id=ingestion_id, now=now
    )
    if not apply_result.pending_questions:
        reset_to_idle(session, telegram_user_id, now=now)
        return _summary_for_statement(apply_result), None

    pending = apply_result.pending_questions[0]
    candidates = [
        {"id": e.id, "label": e.description} for e in pending.entry_candidates
    ]
    # The parsed transaction was already persisted by apply_statement_parse
    # (the matcher creates the row even on ambiguous; only the link is missing).
    # We need to remember the persisted bank_transaction.id so the resolver can
    # update it. The repository was just used by the service, so we look it up
    # by external_id or natural key.
    tx_repo = BankTransactionRepository(session)
    if pending.parsed_tx.external_id is not None:
        bank_tx = tx_repo.find_by_external_id(pending.parsed_tx.external_id)
    else:
        bank_tx = tx_repo.find_by_natural_key(
            pending.parsed_tx.occurred_at,
            pending.parsed_tx.value,
            pending.parsed_tx.description,
        )
    extra = {
        **payload.get("extra", {}),
        "pending_kind": "statement_ambiguous",
        "candidates": candidates,
        "bank_transaction_id": bank_tx.id if bank_tx else None,
    }
    next_payload = encode_pending_state(
        kind="upload",
        step="awaiting_resolve",
        token=payload["token"],
        extra=extra,
    )
    set_state(
        session,
        telegram_user_id,
        state=ConversationState.awaiting_confirmation,
        payload=next_payload,
        now=now,
    )
    header = STATEMENT_AMBIGUOUS_MATCH_TEMPLATE.format(
        description=pending.parsed_tx.description,
        value=_format_value(pending.parsed_tx.value),
    )
    return header, candidates


# ── resolve flows ────────────────────────────────────────────────────────


def resolve_choice(
    session: Session,
    *,
    telegram_user_id: int,
    payload: dict[str, Any],
    kind: str,
    choice: str,
    now: datetime | None = None,
) -> str:
    """Apply a user's resolution and reset to idle.

    `kind` ∈ {pick_card, new_card, pick_match, create_new, no_match}.
    Returns a short reply describing what happened.
    """
    extra = payload.get("extra", {})
    pending_kind = extra.get("pending_kind")

    if kind == "new_card":
        # We don't reset to idle yet — placeholder UX leaves session waiting,
        # but for MVP we just message and reset.
        reset_to_idle(session, telegram_user_id, now=now)
        return REGISTER_NEW_CARD_PLACEHOLDER

    if pending_kind == "delta_ambiguous":
        return _resolve_delta_ambiguous(
            session,
            telegram_user_id=telegram_user_id,
            extra=extra,
            kind=kind,
            choice=choice,
            now=now,
        )
    if pending_kind == "card_resolution":
        return _resolve_card(
            session,
            telegram_user_id=telegram_user_id,
            extra=extra,
            kind=kind,
            choice=choice,
            payload=payload,
            now=now,
        )
    if pending_kind == "invoice_ambiguous":
        return _resolve_invoice_match(
            session,
            telegram_user_id=telegram_user_id,
            extra=extra,
            kind=kind,
            choice=choice,
            now=now,
        )
    if pending_kind == "statement_ambiguous":
        return _resolve_statement_match(
            session,
            telegram_user_id=telegram_user_id,
            extra=extra,
            kind=kind,
            choice=choice,
            now=now,
        )
    raise ValueError(f"unknown pending_kind: {pending_kind!r}")


def _resolve_delta_ambiguous(
    session: Session,
    *,
    telegram_user_id: int,
    extra: dict[str, Any],
    kind: str,
    choice: str,
    now: datetime | None,
) -> str:
    repo = FixedExpenseTemplateRepository(session)
    parsed = extra["parsed_row"]
    value = Decimal(parsed["value"])
    candidates = extra.get("candidates", [])

    if kind == "create_new":
        from polaris.db.enums import ExpenseKind

        repo.upsert(
            FixedExpenseTemplate(
                id=None,
                description=parsed["description"],
                category="other",
                due_day=int(parsed["due_day"]),
                default_value=value,
                kind=ExpenseKind.recurring,
                subscription_subcategory=None,
                commitment_id=None,
                active=True,
                created_at=None,
                disabled_at=None,
                ingestion_id=None,
            )
        )
        reset_to_idle(session, telegram_user_id, now=now)
        return "Template criado."

    if kind == "pick_match":
        idx = int(choice)
        chosen = candidates[idx]
        existing = repo.find_by_description(chosen["label"])
        if existing is None:
            reset_to_idle(session, telegram_user_id, now=now)
            return "Template não encontrado mais; nada feito."
        existing.update_default_value(value)
        repo.save(existing)
        reset_to_idle(session, telegram_user_id, now=now)
        return "Template atualizado."

    raise ValueError(f"unexpected kind for delta_ambiguous: {kind}")


def _resolve_card(
    session: Session,
    *,
    telegram_user_id: int,
    extra: dict[str, Any],
    kind: str,
    choice: str,
    payload: dict[str, Any],
    now: datetime | None,
) -> str:
    if kind != "pick_card":
        raise ValueError(f"unexpected kind for card_resolution: {kind}")

    candidates = extra.get("candidates", [])
    idx = int(choice)
    chosen_id = candidates[idx]["id"]
    persisted_path = Path(extra["path"])
    original_name = extra.get("original_name")

    parse_result = parse_invoice(
        path=persisted_path, original_name=original_name, session=session
    )
    card = CreditCardRepository(session).find_by_id(chosen_id)
    if card is None:
        reset_to_idle(session, telegram_user_id, now=now)
        return "Cartão não encontrado; tente novamente."
    if card.last_four_digits is not None:
        # Keep the parsed header coherent for logs/diagnostics; the service is
        # still forced by `selected_card_id` below.
        parse_result.header.last_four_digits = card.last_four_digits

    ingestion_id = _record_ingestion(
        session,
        persisted_path=str(persisted_path),
        parsed_count=len(parse_result.lines),
        flagged_count=len(parse_result.flagged),
    )
    service = CardsService(session)
    apply_result = service.apply_invoice_parse(
        parse_result,
        ingestion_id=ingestion_id,
        now=now,
        selected_card_id=chosen_id,
    )
    reset_to_idle(session, telegram_user_id, now=now)
    return _summary_for_invoice(apply_result)


def _resolve_invoice_match(
    session: Session,
    *,
    telegram_user_id: int,
    extra: dict[str, Any],
    kind: str,
    choice: str,
    now: datetime | None,
) -> str:
    invoice_id = extra.get("invoice_id")
    parsed = extra["parsed_line"]
    if invoice_id is None:
        reset_to_idle(session, telegram_user_id, now=now)
        return "Fatura não localizada; nada feito."

    purchase_repo = CreditCardPurchaseRepository(session)
    invoice_repo = InvoiceRepository(session)

    if kind == "pick_match":
        idx = int(choice)
        chosen_id = extra["candidates"][idx]["id"]
        purchase = next(
            (
                p
                for p in purchase_repo.list_by_card(
                    _invoice_card_id(session, invoice_id)
                )
                if p.id == chosen_id
            ),
            None,
        )
        if purchase is None:
            reset_to_idle(session, telegram_user_id, now=now)
            return "Compra não encontrada; nada feito."
        line = InvoiceLine(
            id=str(uuid4()),
            invoice_id=invoice_id,
            purchase_id=purchase.id,
            installment_number=int(parsed["installment_current"]),
            value=Decimal(parsed["value"]),
            raw_description=parsed["raw_description"],
        )
        invoice_repo.upsert_line(line)
        reset_to_idle(session, telegram_user_id, now=now)
        return "Linha registrada na compra escolhida."

    if kind == "create_new":
        card_id = _invoice_card_id(session, invoice_id)
        from polaris.cards.domain.services.invoice_matcher import _shift_year_month

        installment_current = int(parsed["installment_current"])
        installments_total = int(parsed["installments_total"])
        last_installment_month = parsed["last_installment_month"]
        # We don't have reference_month here; derive from last_installment_month.
        # last_installment_month - (installments_total - installment_current).
        first_installment_month = _shift_year_month(
            last_installment_month, installments_total - installment_current
        )
        purchase = CreditCardPurchase(
            id=str(uuid4()),
            card_id=card_id,
            description=parsed["description"],
            purchase_date=date.fromisoformat(first_installment_month + "-01"),
            total_value=Decimal(parsed["value"]) * installments_total,
            monthly_value=Decimal(parsed["value"]),
            installments_total=installments_total,
            first_installment_month=first_installment_month,
            last_installment_month=last_installment_month,
            subscription_subcategory=None,
        )
        purchase = purchase_repo.upsert(purchase)
        line = InvoiceLine(
            id=str(uuid4()),
            invoice_id=invoice_id,
            purchase_id=purchase.id,
            installment_number=installment_current,
            value=Decimal(parsed["value"]),
            raw_description=parsed["raw_description"],
        )
        invoice_repo.upsert_line(line)
        reset_to_idle(session, telegram_user_id, now=now)
        return "Compra nova criada e linha registrada."

    raise ValueError(f"unexpected kind for invoice_ambiguous: {kind}")


def _invoice_card_id(session: Session, invoice_id: str) -> str:
    """Look up the `card_id` for the given invoice."""
    from polaris.db.models.credit_card_invoice import CreditCardInvoiceModel

    row = session.get(CreditCardInvoiceModel, invoice_id)
    if row is None:
        raise ValueError(f"invoice {invoice_id} not found")
    return row.card_id


def _resolve_statement_match(
    session: Session,
    *,
    telegram_user_id: int,
    extra: dict[str, Any],
    kind: str,
    choice: str,
    now: datetime | None,
) -> str:
    bank_tx_id = extra.get("bank_transaction_id")
    if bank_tx_id is None:
        reset_to_idle(session, telegram_user_id, now=now)
        return "Transação não localizada; nada feito."

    tx_repo = BankTransactionRepository(session)
    entry_repo = FixedExpenseEntryRepository(session)

    from polaris.db.models.bank_transaction import BankTransactionModel

    tx_row = session.get(BankTransactionModel, bank_tx_id)
    if tx_row is None:
        reset_to_idle(session, telegram_user_id, now=now)
        return "Transação não localizada; nada feito."

    if kind == "pick_match":
        idx = int(choice)
        chosen_id = extra["candidates"][idx]["id"]
        entry = entry_repo.find_by_id(chosen_id)
        if entry is None:
            reset_to_idle(session, telegram_user_id, now=now)
            return "Gasto não encontrado; nada feito."
        from polaris.expenses.mapper import BankTransactionMapper

        tx = BankTransactionMapper.to_entity(tx_row)
        tx.assign_to_entry(entry.id)
        tx_repo.save(tx)
        if entry.mark_paid(now or datetime.now(UTC)):
            entry_repo.save(entry)
        reset_to_idle(session, telegram_user_id, now=now)
        return "Transação ligada ao gasto e marcada como paga."

    if kind == "no_match":
        # transaction stays without entry_id; nothing else to do
        reset_to_idle(session, telegram_user_id, now=now)
        return "Mantido como gasto pontual."

    raise ValueError(f"unexpected kind for statement_ambiguous: {kind}")


# ── PTB entry points ─────────────────────────────────────────────────────


async def handle_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None or query.data is None or query.from_user is None:
        return
    await query.answer()

    try:
        kind, token, choice = parse_callback_data(query.data)
    except ValueError:
        await query.edit_message_text("Mensagem inválida.")
        return

    user_id = query.from_user.id
    with _engine_module.get_session() as session:
        from polaris.conversation import get_or_create_session

        row = get_or_create_session(session, user_id)
        if row.state == ConversationState.idle:
            await query.edit_message_text(ALREADY_PROCESSED)
            return
        if is_expired(row):
            reset_to_idle(session, user_id)
            session.commit()
            await query.edit_message_text(SESSION_EXPIRED)
            return
        payload = row.state_payload or {}
        if payload.get("token") != token:
            await query.edit_message_text(ALREADY_PROCESSED)
            return

        try:
            if kind == "cancel":
                reset_to_idle(session, user_id)
                session.commit()
                await query.edit_message_text(CANCELED)
                return

            if kind == "confirm":
                reply, candidates = confirm_classification(
                    session, telegram_user_id=user_id, payload=payload
                )
                keyboard_payload = row.state_payload or payload
                session.commit()
                if candidates is None:
                    await query.edit_message_text(reply)
                else:
                    await query.edit_message_text(
                        reply,
                        reply_markup=_keyboard_for_candidates(
                            token, keyboard_payload, candidates
                        ),
                    )
                return

            reply = resolve_choice(
                session,
                telegram_user_id=user_id,
                payload=payload,
                kind=kind,
                choice=choice,
            )
            session.commit()
            await query.edit_message_text(reply)
        except Exception:
            logger.exception("callback_handler: failed for user={} kind={}", user_id, kind)
            session.rollback()
            raise


def _keyboard_for_candidates(
    token: str, payload: dict[str, Any], candidates: list[dict[str, Any]]
):
    """Pick the right keyboard variant based on the pending kind."""
    extra = payload.get("extra", {})
    pending_kind = extra.get("pending_kind")
    items = [(c["label"], c["id"]) for c in candidates]
    if pending_kind == "card_resolution":
        return select_card_keyboard(token, items)
    if pending_kind == "statement_ambiguous":
        return select_no_match_keyboard(token, items)
    if pending_kind in {"delta_ambiguous", "invoice_ambiguous"}:
        return select_match_keyboard(token, items)
    # default — generic match keyboard
    return select_match_keyboard(token, items)
