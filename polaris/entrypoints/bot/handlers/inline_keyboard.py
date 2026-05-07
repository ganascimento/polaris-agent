"""Inline keyboard builders for the upload confirmation flow."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from polaris.entrypoints.bot.handlers._payload import make_callback_data


def confirm_classification_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Confirmar",
                    callback_data=make_callback_data("confirm", token, "yes"),
                ),
                InlineKeyboardButton(
                    "❌ Cancelar",
                    callback_data=make_callback_data("cancel", token, "x"),
                ),
            ]
        ]
    )


def select_card_keyboard(token: str, cards: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    """One row per card (label, id) + 'Cadastrar novo' + 'Cancelar'."""
    rows = [
        [
            InlineKeyboardButton(
                label,
                callback_data=make_callback_data("pick_card", token, str(idx)),
            )
        ]
        for idx, (label, _id) in enumerate(cards)
    ]
    rows.append(
        [
            InlineKeyboardButton(
                "➕ Cadastrar novo cartão",
                callback_data=make_callback_data("new_card", token, "new"),
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                "❌ Cancelar",
                callback_data=make_callback_data("cancel", token, "x"),
            )
        ]
    )
    return InlineKeyboardMarkup(rows)


def select_match_keyboard(
    token: str,
    candidates: list[tuple[str, str]],
    *,
    create_label: str = "➕ Criar novo",
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                label,
                callback_data=make_callback_data("pick_match", token, str(idx)),
            )
        ]
        for idx, (label, _id) in enumerate(candidates)
    ]
    rows.append(
        [
            InlineKeyboardButton(
                create_label,
                callback_data=make_callback_data("create_new", token, "new"),
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                "❌ Cancelar",
                callback_data=make_callback_data("cancel", token, "x"),
            )
        ]
    )
    return InlineKeyboardMarkup(rows)


def select_no_match_keyboard(token: str, candidates: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    """Like `select_match_keyboard` but the secondary action says
    'Não casar (é gasto pontual)' instead of 'Criar novo'."""
    rows = [
        [
            InlineKeyboardButton(
                label,
                callback_data=make_callback_data("pick_match", token, str(idx)),
            )
        ]
        for idx, (label, _id) in enumerate(candidates)
    ]
    rows.append(
        [
            InlineKeyboardButton(
                "➖ Não casar (é gasto pontual)",
                callback_data=make_callback_data("no_match", token, "skip"),
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                "❌ Cancelar",
                callback_data=make_callback_data("cancel", token, "x"),
            )
        ]
    )
    return InlineKeyboardMarkup(rows)
