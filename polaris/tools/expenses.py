from datetime import UTC, datetime
from decimal import Decimal

from langchain_core.tools import StructuredTool
from loguru import logger
from pydantic import ValidationError

from polaris.expenses.domain.exceptions import (
    AmbiguousEntryError,
    AmbiguousTemplateError,
    EntryAlreadyPaidError,
    EntryHasTemplateError,
    EntryNotFoundError,
    EntryNotMaterializedError,
    InvalidTemplateError,
    NoMatchingTemplateError,
    TemplateAlreadyDisabledError,
    TemplateNotFoundError,
)
from polaris.expenses.service import ExpensesService
from polaris.infra.db import engine as _engine_module
from polaris.tools._schemas.expenses import (
    AddExpenseTemplateInput,
    AddOneShotExpenseInput,
    CorrectTransactionCategoryInput,
    DeleteOneShotExpenseInput,
    DisableExpenseTemplateInput,
    FindEntriesByDescriptionInput,
    GetExpenseHistoryInput,
    GetSpendByCategoryInput,
    GetTransactionsInput,
    ListExpensesInput,
    ListExpenseTemplatesInput,
    MarkExpensePaidInput,
    UpdateExpenseTemplateInput,
    UpdateExpenseValueInput,
)
from polaris.tools.envelope import Result, ResultCode
from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = (
    "expenses: fixed/one-off OUTFLOWS — templates, monthly entries, payments, "
    "bank transactions, spend by category, category corrections. Route add/pay/"
    "delete/retroactive expense capability questions here. Do NOT route "
    "salary/renda/income registration here — that belongs to analysis."
)


def _now() -> datetime:
    return datetime.now(UTC)


def _entry_to_dict(entry) -> dict:
    return {
        "id": entry.id,
        "description": entry.description,
        "due_date": entry.due_date.isoformat(),
        "value": str(entry.value),
        "paid": entry.paid,
        "paid_at": entry.paid_at.isoformat() if entry.paid_at else None,
        "category": entry.category,
        "template_id": entry.template_id,
        "reference_month": entry.reference_month,
    }


def _template_to_dict(template) -> dict:
    return {
        "id": template.id,
        "description": template.description,
        "default_value": str(template.default_value),
        "due_day": template.due_day,
        "category": template.category,
        "kind": template.kind.value,
        "active": template.active,
        "subscription_subcategory": (
            template.subscription_subcategory.value if template.subscription_subcategory else None
        ),
        "commitment_id": template.commitment_id,
    }


def _bank_tx_to_dict(tx) -> dict:
    return {
        "id": tx.id,
        "occurred_at": tx.occurred_at.isoformat(),
        "value": str(tx.value),
        "description": tx.description,
        "raw_description": tx.raw_description,
        "category": tx.category,
        "entry_id": tx.entry_id,
    }


def _candidates_hint(candidates: list) -> str:
    parts = []
    for c in candidates[:10]:
        parts.append(f"{c.id}: {c.description} (R$ {c.value})")
    return "; ".join(parts)


def _list_expenses(args: ListExpensesInput) -> Result:
    now = _now()
    ref = args.reference_month or now.strftime("%Y-%m")
    paid_filter: bool | None = None
    if args.paid_only:
        paid_filter = True
    elif args.unpaid_only:
        paid_filter = False
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            entries = service.list_entries(ref, paid=paid_filter, category=args.category)
            # Compute month-wide totals independently of the filter so the LLM
            # always sees the full picture (avoids hallucinated "everything is
            # paid" when the call happened to use unpaid_only=False with no
            # outflows imported, etc.). Category filter is preserved when set,
            # since a category-scoped question expects category-scoped totals.
            all_entries = service.list_entries(ref, paid=None, category=args.category)
            template_count = (
                len(service.list_templates(include_inactive=False)) if not all_entries else 0
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    paid_entries = [e for e in all_entries if e.paid]
    unpaid_entries = [e for e in all_entries if not e.paid]
    total_paid = sum((e.value for e in paid_entries), Decimal("0"))
    total_unpaid = sum((e.value for e in unpaid_entries), Decimal("0"))
    payload: dict = {
        "reference_month": ref,
        "entries": [_entry_to_dict(e) for e in entries],
        "total_count": len(entries),
        "month_totals": {
            "paid_count": len(paid_entries),
            "unpaid_count": len(unpaid_entries),
            "total_count": len(all_entries),
            "total_paid_value": str(total_paid),
            "total_unpaid_value": str(total_unpaid),
            "total_value": str(total_paid + total_unpaid),
        },
    }
    if not all_entries and template_count > 0:
        payload["hint"] = (
            f"no entries materialised for {ref} yet, but {template_count} active "
            f"template(s) exist. If the user asked for the master list of recurring "
            f"obligations, call list_expense_templates instead."
        )
    return Result.from_ok(payload)


def _resolve_failure(exc: EntryNotFoundError) -> Result:
    """Map _resolve_open_entry failures to envelope results with friendly hints
    that tell the orchestrator (and the user) what to do next."""
    if isinstance(exc, EntryNotMaterializedError):
        return Result.from_fail(
            ResultCode.not_found,
            str(exc),
            retry_hint=(
                f"the active template {exc.description!r} has no entry for "
                f"{exc.reference_month}; ask the user whether to materialise "
                f"the month before retrying"
            ),
        )
    if isinstance(exc, NoMatchingTemplateError):
        return Result.from_fail(
            ResultCode.not_found,
            str(exc),
            retry_hint=(
                f"no active fixed expense template matches {exc.description!r}; "
                f"ask the user to confirm the description or register the expense"
            ),
        )
    return Result.from_fail(ResultCode.not_found, str(exc))


def _mark_expense_paid(args: MarkExpensePaidInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                entry = service.mark_paid(
                    entry_id=args.entry_id,
                    description=args.description,
                    reference_month=args.reference_month,
                    now=now,
                )
            except EntryAlreadyPaidError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    str(exc),
                    retry_hint="entry already paid; no action needed",
                )
            except EntryNotFoundError as exc:
                session.rollback()
                return _resolve_failure(exc)
            except AmbiguousEntryError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    f"multiple entries match: {len(exc.candidates)}",
                    retry_hint=f"candidates: {_candidates_hint(exc.candidates)}",
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "entry_id": entry.id,
            "description": entry.description,
            "paid_at": entry.paid_at.isoformat() if entry.paid_at else None,
            "value": str(entry.value),
        }
    )


def _update_expense_value(args: UpdateExpenseValueInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                entry, old = service.update_entry_value(
                    entry_id=args.entry_id,
                    description=args.description,
                    reference_month=args.reference_month,
                    new_value=args.new_value,
                    now=now,
                )
            except EntryAlreadyPaidError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    str(exc),
                    retry_hint="entry already paid; cannot update its value",
                )
            except EntryNotFoundError as exc:
                session.rollback()
                return _resolve_failure(exc)
            except AmbiguousEntryError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    f"multiple entries match: {len(exc.candidates)}",
                    retry_hint=f"candidates: {_candidates_hint(exc.candidates)}",
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "entry_id": entry.id,
            "description": entry.description,
            "old_value": str(old),
            "new_value": str(entry.value),
        }
    )


def _add_expense_template(args: AddExpenseTemplateInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                template = service.add_template(
                    description=args.description,
                    default_value=args.default_value,
                    due_day=args.due_day,
                    category=args.category,
                    kind=args.kind,
                    subscription_subcategory=args.subscription_subcategory,
                    commitment_id=args.commitment_id,
                    now=now,
                )
            except InvalidTemplateError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    str(exc),
                    retry_hint="use update_expense_template to modify",
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
    payload = _template_to_dict(template)
    payload["materialization_note"] = "this template will be materialised on the 1st of next month"
    return Result.from_ok(payload)


def _update_expense_template(args: UpdateExpenseTemplateInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                template, changes = service.update_template(
                    template_id=args.template_id,
                    description=args.description,
                    new_default_value=args.new_default_value,
                    new_due_day=args.new_due_day,
                    new_category=args.new_category,
                )
            except TemplateNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except AmbiguousTemplateError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    f"multiple templates match: {len(exc.candidates)}",
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
    payload = _template_to_dict(template)
    payload["old"] = {
        k: (str(v) if isinstance(v, Decimal) else v) for k, v in changes["old"].items()
    }
    payload["new"] = {
        k: (str(v) if isinstance(v, Decimal) else v) for k, v in changes["new"].items()
    }
    return Result.from_ok(payload)


def _disable_expense_template(args: DisableExpenseTemplateInput) -> Result:
    if not args.confirm:
        with _engine_module.get_session() as session:
            try:
                service = ExpensesService(session)
                try:
                    template = service.resolve_template(
                        template_id=args.template_id, description=args.description
                    )
                except TemplateNotFoundError as exc:
                    return Result.from_fail(ResultCode.not_found, str(exc))
            finally:
                session.rollback()
        return Result.from_fail(
            ResultCode.permission_denied,
            (
                f"you are about to disable template {template.description!r} "
                f"(default_value={template.default_value})"
            ),
            retry_hint="reply confirm to proceed",
        )
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                template, deleted_entries = service.disable_template(
                    template_id=args.template_id,
                    description=args.description,
                    confirmed=True,
                    now=now,
                )
            except TemplateNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except TemplateAlreadyDisabledError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.invalid_args, f"already disabled: {exc}")
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "template_id": template.id,
            "description": template.description,
            "active": False,
            "deleted_unpaid_entries": deleted_entries,
        }
    )


def _delete_one_shot_expense(args: DeleteOneShotExpenseInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                deleted = service.delete_one_shot_entry(
                    entry_id=args.entry_id,
                    description=args.description,
                    reference_month=args.reference_month,
                    now=now,
                )
            except EntryHasTemplateError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    str(exc),
                    retry_hint=(
                        "this entry was materialised from a fixed-expense template; "
                        "call disable_expense_template instead so future months don't "
                        "recreate it"
                    ),
                )
            except EntryNotFoundError as exc:
                session.rollback()
                return _resolve_failure(exc)
            except AmbiguousEntryError as exc:
                session.rollback()
                return Result.from_fail(
                    ResultCode.invalid_args,
                    f"multiple entries match: {len(exc.candidates)}",
                    retry_hint=f"candidates: {_candidates_hint(exc.candidates)}",
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(_entry_to_dict(deleted))


def _find_entries_by_description(args: FindEntriesByDescriptionInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            entries = service.find_entries_by_description(
                description=args.description,
                months_back=args.months_back,
                now=now,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    total_value = sum((e.value for e in entries), Decimal("0"))
    paid_value = sum((e.value for e in entries if e.paid), Decimal("0"))
    return Result.from_ok(
        {
            "description_query": args.description,
            "months_back": args.months_back,
            "entries": [_entry_to_dict(e) for e in entries],
            "total_count": len(entries),
            "totals": {
                "total_value": str(total_value),
                "total_paid_value": str(paid_value),
                "total_unpaid_value": str(total_value - paid_value),
            },
        }
    )


def _add_one_shot_expense(args: AddOneShotExpenseInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            entry = service.add_one_shot_entry(
                description=args.description,
                value=args.value,
                due_date=args.due_date,
                category=args.category,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(_entry_to_dict(entry))


def _list_expense_templates(args: ListExpenseTemplatesInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            templates = service.list_templates(include_inactive=args.include_inactive)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "templates": [_template_to_dict(t) for t in templates],
            "total_count": len(templates),
        }
    )


def _get_expense_history(args: GetExpenseHistoryInput) -> Result:
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                template, entries = service.get_template_history(
                    template_id=args.template_id,
                    description=args.description,
                    months_back=args.months_back,
                )
            except TemplateNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "template_id": template.id,
            "description": template.description,
            "entries": [
                {
                    "reference_month": e.reference_month,
                    "value": str(e.value),
                    "paid": e.paid,
                    "paid_at": e.paid_at.isoformat() if e.paid_at else None,
                }
                for e in entries
            ],
            "total_count": len(entries),
        }
    )


def _get_transactions(args: GetTransactionsInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            rows, total, df, dt = service.find_transactions(
                date_from=args.date_from,
                date_to=args.date_to,
                category=args.category,
                min_value=args.min_value,
                max_value=args.max_value,
                limit=args.limit,
                offset=args.offset,
                now=now,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(
        {
            "transactions": [_bank_tx_to_dict(t) for t in rows],
            "total_count": total,
            "has_more": args.offset + len(rows) < total,
            "limit": args.limit,
            "offset": args.offset,
            "date_from": df.isoformat(),
            "date_to": dt.isoformat(),
        }
    )


def _get_spend_by_category(args: GetSpendByCategoryInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            agg, df, dt = service.aggregate_spend_by_category(
                reference_month=args.reference_month,
                months_back=args.months_back,
                date_from=args.date_from,
                date_to=args.date_to,
                now=now,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    total = sum(agg.values(), Decimal("0"))
    return Result.from_ok(
        {
            "by_category": {k: str(v) for k, v in agg.items()},
            "total_outflows": str(total),
            "date_from": df.isoformat(),
            "date_to": dt.isoformat(),
        }
    )


def _correct_transaction_category(args: CorrectTransactionCategoryInput) -> Result:
    now = _now()
    with _engine_module.get_session() as session:
        try:
            service = ExpensesService(session)
            try:
                payload = service.correct_category(
                    source_type=args.source_type,
                    record_id=args.record_id,
                    new_category=args.new_category,
                    propagate_to_template=args.propagate_to_template,
                    now=now,
                )
            except EntryNotFoundError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.not_found, str(exc))
            except ValueError as exc:
                session.rollback()
                return Result.from_fail(ResultCode.invalid_args, str(exc))
            session.commit()
        except Exception:
            session.rollback()
            raise
    return Result.from_ok(payload)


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
        "list_expenses",
        (
            "List materialized fixed_expense_entry rows for one month (default current). "
            "Use for month bills/due/paid/unpaid questions. Filters: paid_only, "
            "unpaid_only, category. Includes `month_totals`; use it for totals. "
            "For the recurring master list, use list_expense_templates."
        ),
        _list_expenses,
        ListExpensesInput,
    ),
    (
        "mark_expense_paid",
        (
            "Mark a fixed expense entry paid by entry_id or description+month. "
            "Triggers: 'paguei', 'já paguei', 'foi pago'. Does not delete; for "
            "'remove/exclua/apaga' use delete_one_shot_expense instead."
        ),
        _mark_expense_paid,
        MarkExpensePaidInput,
    ),
    (
        "delete_one_shot_expense",
        (
            "Hard-delete a one-off fixed_expense_entry (template_id=null). "
            "Use for remove/exclua/apaga/delete. Refuses templated entries; "
            "disable_expense_template handles those. Accepts entry_id or description+month."
        ),
        _delete_one_shot_expense,
        DeleteOneShotExpenseInput,
    ),
    (
        "find_entries_by_description",
        (
            "Search fixed_expense_entry rows over N months by description "
            "(accent/case-insensitive substring). Triggers: 'quais gastos com X "
            "tenho?', 'me lista os pagamentos de Y', 'mostra os Z que registrei'. "
            "Returns paid/unpaid, templated/one-off entries plus totals. Default "
            "months_back=12, max 60."
        ),
        _find_entries_by_description,
        FindEntriesByDescriptionInput,
    ),
    (
        "update_expense_value",
        (
            "Override the value of a single entry in a reference month "
            "(does not update the template default)."
        ),
        _update_expense_value,
        UpdateExpenseValueInput,
    ),
    (
        "add_expense_template",
        (
            "Create a new fixed_expense_template (master list entry) for an "
            "OUTFLOW. Materialisation runs on the 1st of next month. Do NOT "
            "use this to register salary/renda/income — use set_monthly_income "
            "(analysis group) instead; category 'income' is rejected."
        ),
        _add_expense_template,
        AddExpenseTemplateInput,
    ),
    (
        "update_expense_template",
        (
            "Update default_value, due_day or category of an existing template. "
            "Does not retroactively update existing entries."
        ),
        _update_expense_template,
        UpdateExpenseTemplateInput,
    ),
    (
        "disable_expense_template",
        ("Disable a template (active=false). Destructive: requires confirm=true."),
        _disable_expense_template,
        DisableExpenseTemplateInput,
    ),
    (
        "add_one_shot_expense",
        (
            "Create one-off fixed_expense_entry (template_id=null) for an OUTFLOW. "
            "due_date may be past/present/future; past dates cover retroactive "
            "expenses. reference_month is derived from due_date. Do NOT use this "
            "to register salary/renda/income — use set_monthly_income (analysis "
            "group) instead; category 'income' is rejected."
        ),
        _add_one_shot_expense,
        AddOneShotExpenseInput,
    ),
    (
        "list_expense_templates",
        (
            "List recurring fixed-expense templates, i.e. the durable master list "
            "(not per-month entries). Active only by default; include_inactive=true "
            "also returns disabled templates. For a specific month, use list_expenses."
        ),
        _list_expense_templates,
        ListExpenseTemplatesInput,
    ),
    (
        "get_expense_history",
        ("Return entries for a template across the last N months (default 12)."),
        _get_expense_history,
        GetExpenseHistoryInput,
    ),
    (
        "get_transactions",
        (
            "List bank_transaction rows filtered by date range, category, "
            "value range. Paginated (default limit=50, max 200)."
        ),
        _get_transactions,
        GetTransactionsInput,
    ),
    (
        "get_spend_by_category",
        (
            "Aggregate outflows by category for a period "
            "(reference_month, months_back, or date range)."
        ),
        _get_spend_by_category,
        GetSpendByCategoryInput,
    ),
    (
        "correct_transaction_category",
        (
            "Correct a record category. source_type: bank_transaction, "
            "credit_card_invoice_line (updates purchase), or fixed_expense_entry "
            "(optionally propagates to template/future entries). Updates user_correction cache."
        ),
        _correct_transaction_category,
        CorrectTransactionCategoryInput,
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
        name="expenses",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
