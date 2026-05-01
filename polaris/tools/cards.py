from datetime import UTC, date, datetime

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import ValidationError

from polaris.cards.domain.exceptions import (
    AmbiguousCardError,
    AmbiguousPurchaseError,
    CardAlreadyDisabledError,
    CardNotFoundError,
    InvalidCreditCardError,
    InvoiceNotFoundError,
    PurchaseNotFoundError,
)
from polaris.cards.repository import CreditCardRepository
from polaris.cards.service import CardsService
from polaris.db import engine as _engine_module
from polaris.db.enums import CreditCardBrand, InvoiceStatus
from polaris.tools._schemas.cards import (
    AddCardInput,
    DisableCardInput,
    GetInvoiceTotalInput,
    GetPurchaseHistoryInput,
    ListCardsInput,
    ListInvoicesInput,
    ListPurchasesActiveInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = "credit cards, invoices, installment purchases"


def _now() -> datetime:
    return datetime.now(UTC)


def _today() -> date:
    return _now().date()


def _card_to_dict(card) -> dict:
    return {
        "id": card.id,
        "nickname": card.nickname,
        "last_four_digits": card.last_four_digits,
        "brand": card.brand.value if isinstance(card.brand, CreditCardBrand) else card.brand,
        "closing_day": card.closing_day,
        "active": card.active,
    }


def _invoice_to_dict(invoice, card_nickname: str | None = None) -> dict:
    status = invoice.status
    return {
        "id": invoice.id,
        "card_id": invoice.card_id,
        "card_nickname": card_nickname,
        "reference_month": invoice.reference_month,
        "closing_date": invoice.closing_date.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "total_value": str(invoice.total_value),
        "status": status.value if isinstance(status, InvoiceStatus) else status,
    }


def _purchase_active_to_dict(
    purchase, *, current_month: str, card_nickname: str | None = None
) -> dict:
    remaining = purchase.installments_remaining(current_month=current_month)
    paid = purchase.installments_paid(current_month=current_month)
    sub = purchase.subscription_subcategory
    return {
        "purchase_id": purchase.id,
        "card_id": purchase.card_id,
        "card_nickname": card_nickname,
        "description": purchase.description,
        "monthly_value": str(purchase.monthly_value),
        "total_value": str(purchase.total_value),
        "installments_total": purchase.installments_total,
        "installments_paid": paid,
        "installments_remaining": remaining,
        "last_installment_month": purchase.last_installment_month,
        "subscription_subcategory": sub.value if sub is not None else None,
    }


def _purchase_to_dict(purchase) -> dict:
    sub = purchase.subscription_subcategory
    return {
        "id": purchase.id,
        "card_id": purchase.card_id,
        "description": purchase.description,
        "purchase_date": purchase.purchase_date.isoformat(),
        "monthly_value": str(purchase.monthly_value),
        "total_value": str(purchase.total_value),
        "installments_total": purchase.installments_total,
        "first_installment_month": purchase.first_installment_month,
        "last_installment_month": purchase.last_installment_month,
        "category": purchase.category,
        "subscription_subcategory": sub.value if sub is not None else None,
    }


def _line_to_dict(line) -> dict:
    return {
        "id": line.id,
        "invoice_id": line.invoice_id,
        "purchase_id": line.purchase_id,
        "installment_number": line.installment_number,
        "value": str(line.value),
        "raw_description": line.raw_description,
    }


def _nicknames_by_id(session, card_ids: set[str]) -> dict[str, str]:
    if not card_ids:
        return {}
    repo = CreditCardRepository(session)
    out: dict[str, str] = {}
    for cid in card_ids:
        card = repo.find_by_id(cid)
        if card is not None:
            out[cid] = card.nickname
    return out


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _list_cards(args: ListCardsInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            cards = service.list_cards(include_inactive=args.include_inactive)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"cards": [_card_to_dict(c) for c in cards]})


def _add_card(args: AddCardInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            try:
                card = service.add_card(
                    nickname=args.nickname,
                    last_four_digits=args.last_four_digits,
                    brand=CreditCardBrand(args.brand),
                    closing_day=args.closing_day,
                )
            except InvalidCreditCardError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.invalid_args, str(exc))
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(_card_to_dict(card))


def _disable_card(args: DisableCardInput) -> Result:
    if not args.confirm:
        with _engine_module.get_session() as session:
            try:
                service = CardsService(session)
                try:
                    card = service.resolve_card(card_id=args.card_id, nickname=args.nickname)
                except CardNotFoundError as exc:
                    return Result.from_fail(ResultCode.not_found, str(exc))
            finally:
                session.rollback()
        return Result.from_fail(
            ResultCode.permission_denied,
            f"you are about to disable card {card.nickname!r}",
            retry_hint="reply confirm to proceed",
        )
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            try:
                card = service.disable_card(
                    card_id=args.card_id,
                    nickname=args.nickname,
                    confirmed=True,
                    now=_now(),
                )
            except CardNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except CardAlreadyDisabledError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.invalid_args, str(exc))
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok({"card_id": card.id, "nickname": card.nickname, "active": False})


def _list_invoices(args: ListInvoicesInput) -> Result:
    status_enum = InvoiceStatus(args.status) if args.status is not None else None
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            try:
                invoices = service.list_invoices(
                    card_id=args.card_id,
                    nickname=args.nickname,
                    reference_month=args.reference_month,
                    status=status_enum,
                )
            except CardNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            nicknames = _nicknames_by_id(session, {inv.card_id for inv in invoices})
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "invoices": [_invoice_to_dict(inv, nicknames.get(inv.card_id)) for inv in invoices],
            "total_count": len(invoices),
        }
    )


def _list_purchases_active(args: ListPurchasesActiveInput) -> Result:
    today = _today()
    current_month = today.strftime("%Y-%m")
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            try:
                purchases = service.list_active_purchases(
                    card_id=args.card_id, nickname=args.nickname, today=today
                )
            except CardNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            nicknames = _nicknames_by_id(session, {p.card_id for p in purchases})
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "purchases": [
                _purchase_active_to_dict(
                    p, current_month=current_month, card_nickname=nicknames.get(p.card_id)
                )
                for p in purchases
            ]
        }
    )


def _get_purchase_history(args: GetPurchaseHistoryInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            try:
                purchase, lines = service.get_purchase_history(
                    purchase_id=args.purchase_id,
                    description=args.description,
                    card_id=args.card_id,
                    nickname=args.nickname,
                )
            except PurchaseNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except CardNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except AmbiguousPurchaseError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    f"ambiguous: {len(exc.candidates)} purchases match",
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "purchase": _purchase_to_dict(purchase),
            "lines": [_line_to_dict(ln) for ln in lines],
        }
    )


def _get_invoice_total(args: GetInvoiceTotalInput) -> Result:
    today = _today()
    with _engine_module.get_session() as session:
        try:
            service = CardsService(session)
            try:
                invoice = service.get_invoice_total(
                    card_id=args.card_id,
                    nickname=args.nickname,
                    reference_month=args.reference_month,
                    today=today,
                )
            except CardNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except AmbiguousCardError as exc:
                session.rollback()
                nicknames = [c.nickname for c in exc.candidates]
                return Result.from_fail(
                    ResultCode.invalid_args,
                    "specify card_id or nickname (multiple active cards)",
                    retry_hint=f"active cards: {nicknames}",
                )
            except InvoiceNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            card_nickname = _nicknames_by_id(session, {invoice.card_id}).get(invoice.card_id)
            line_count = len(invoice.lines) if invoice.lines is not None else 0
            session.commit()
        except Exception:
            session.rollback()
            raise
    payload = _invoice_to_dict(invoice, card_nickname)
    payload["line_count"] = line_count
    return Result.from_ok(payload)


# ---------------------------------------------------------------------------
# Wrapping + registration
# ---------------------------------------------------------------------------


def _wrap(handler, model, name: str):
    def _wrapped(**kwargs) -> Result:
        try:
            args = model(**kwargs)
        except ValidationError as exc:
            logger.warning("tool {} input rejected by pydantic: {}", name, exc)
            first = exc.errors()[0] if exc.errors() else {"msg": "validation failed"}
            return Result.from_fail(
                ResultCode.invalid_args,
                f"invalid arguments: {first.get('msg', 'validation failed')}",
                retry_hint="check the schema and retry",
            )
        return handler(args)

    _wrapped.__name__ = name
    return _wrapped


_TOOL_DEFS: list[tuple[str, str, callable, type]] = [
    (
        "list_cards",
        "List registered credit cards. Active only by default.",
        _list_cards,
        ListCardsInput,
    ),
    (
        "add_card",
        (
            "Register a new credit card (nickname, optional last_four_digits, "
            "brand, optional closing_day)."
        ),
        _add_card,
        AddCardInput,
    ),
    (
        "disable_card",
        "Disable a credit card (active=false). Destructive: requires confirm=true.",
        _disable_card,
        DisableCardInput,
    ),
    (
        "list_invoices",
        (
            "List credit_card_invoice rows. Optional filters: card_id/nickname, "
            "reference_month, status."
        ),
        _list_invoices,
        ListInvoicesInput,
    ),
    (
        "list_purchases_active",
        "List installment purchases still in progress (last_installment_month >= current).",
        _list_purchases_active,
        ListPurchasesActiveInput,
    ),
    (
        "get_purchase_history",
        "Return all installment lines for a purchase, identified by id or by description+card.",
        _get_purchase_history,
        GetPurchaseHistoryInput,
    ),
    (
        "get_invoice_total",
        "Total of a card's invoice in a reference month (defaults to current).",
        _get_invoice_total,
        GetInvoiceTotalInput,
    ),
]


def get_tools(context: ToolContext | None = None) -> list[StructuredTool]:
    _ = context
    return [
        StructuredTool.from_function(
            name=name,
            description=desc,
            func=_wrap(handler, schema, name),
            args_schema=schema,
        )
        for name, desc, handler, schema in _TOOL_DEFS
    ]


register_group(
    ToolGroup(
        name="cards",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
