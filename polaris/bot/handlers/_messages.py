"""Bot user-facing message helpers — thin wrappers over `t()`.

Every string the bot sends to the user resolves through `polaris.i18n.t()`,
which reads the active locale from `locale_config` and looks up the catalog
in `polaris/i18n/locales/<locale>.json`. Adding a new message means: add the
key to both JSONs, then add a helper here.
"""

from __future__ import annotations

from polaris.i18n import t


def pdf_image_rejected() -> str:
    return t("bot.pdf_image_rejected")


def unknown_file() -> str:
    return t("bot.unknown_file")


def budget_exceeded(*, spent: object, limit: object) -> str:
    return t("bot.budget_exceeded", spent=spent, limit=limit)


def confirm_classification(*, category: str) -> str:
    return t("bot.confirm_classification", category=category)


def confirm_parse(*, summary: str) -> str:
    return t("bot.confirm_parse", summary=summary)


def canceled() -> str:
    return t("bot.canceled")


def session_expired() -> str:
    return t("bot.session_expired")


def already_processed() -> str:
    return t("bot.already_processed")


def card_not_found(*, last_four: str) -> str:
    return t("bot.card_not_found", last_four=last_four)


def card_ambiguous(*, last_four: str) -> str:
    return t("bot.card_ambiguous", last_four=last_four)


def register_new_card_placeholder() -> str:
    return t("bot.register_new_card_placeholder")


def invoice_ambiguous_match(*, description: str, value: object) -> str:
    return t("bot.invoice_ambiguous_match", description=description, value=value)


def statement_ambiguous_match(*, description: str, value: object) -> str:
    return t("bot.statement_ambiguous_match", description=description, value=value)


def delta_ambiguous_match(*, description: str, value: object) -> str:
    return t("bot.delta_ambiguous_match", description=description, value=value)


def summary_spreadsheet(*, created: int, updated: int, disabled: int, unchanged: int) -> str:
    return t(
        "bot.summary_spreadsheet",
        created=created,
        updated=updated,
        disabled=disabled,
        unchanged=unchanged,
    )


def summary_invoice(*, purchases_created: int, purchases_matched: int, lines: int) -> str:
    return t(
        "bot.summary_invoice",
        purchases_created=purchases_created,
        purchases_matched=purchases_matched,
        lines=lines,
    )


def summary_statement(*, created: int, updated: int, duplicates: int, paid: int) -> str:
    return t(
        "bot.summary_statement",
        created=created,
        updated=updated,
        duplicates=duplicates,
        paid=paid,
    )
