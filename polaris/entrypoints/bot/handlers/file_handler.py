"""Telegram document handler.

Pipeline (per PRD §5.1.6 / §9.1 / §9.2):
1. Persist the upload to `${DATA_DIR}/uploads/<telegram_user_id>/<token><ext>`.
2. Classify (LLM + heuristic).
3. Branch by category and present an inline keyboard for confirmation.
4. Stash the path + category + token in `conversation_session.state_payload`
   so `callback_handler` can resume on the user's button click.

Heavy lifting (parse + apply + persistence) happens in the callback handler
once the user confirms — we don't apply anything before consent.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from loguru import logger
from telegram import Update
from telegram.error import TimedOut
from telegram.ext import ContextTypes

from polaris.conversation import set_state
from polaris.entrypoints.bot.gateway import authorize_or_log
from polaris.entrypoints.bot.handlers._messages import (
    budget_exceeded,
    confirm_classification,
    download_timeout,
    pdf_image_rejected,
    unknown_file,
)
from polaris.entrypoints.bot.handlers._payload import encode_pending_state, new_token
from polaris.entrypoints.bot.handlers._typing import typing_indicator
from polaris.entrypoints.bot.handlers.inline_keyboard import confirm_classification_keyboard
from polaris.infra.config import get_settings
from polaris.infra.db import engine as _engine_module
from polaris.infra.db.enums import ConversationState
from polaris.infra.llm.budget import BudgetExceededError
from polaris.ingestion.file_classifier import (
    PdfImageError,
    UnknownFileError,
    classify_file,
)


def _category_label(category: str) -> str:
    return {
        "fixed_expenses_spreadsheet": "planilha de gastos fixos",
        "credit_card_invoice": "fatura de cartão",
        "bank_statement": "extrato bancário",
    }.get(category, category)


def _persist_upload(
    *, src_path: Path, telegram_user_id: int, token: str, original_name: str | None
) -> Path:
    """Copy the downloaded file to a stable per-user location."""
    settings = get_settings()
    base = Path(settings.data_dir) / "uploads" / str(telegram_user_id)
    base.mkdir(parents=True, exist_ok=True)
    suffix = Path(original_name).suffix if original_name else src_path.suffix
    dst = base / f"{token}{suffix}"
    dst.write_bytes(src_path.read_bytes())
    return dst


def _record_failure(*, persisted_path: Path, error_message: str) -> None:
    """Open a fresh session and persist a `failed` ingestion_log row.

    Used when classification rejects the file (PDF image, unknown, budget).
    Owns its own transaction because the rejection path rolled back the
    classifier's session.
    """
    from polaris.ingestion.audit import IngestionLogService

    try:
        with _engine_module.get_session() as session:
            IngestionLogService(session).record_failed(
                uploaded_file_ref=str(persisted_path),
                error_message=error_message,
            )
            session.commit()
    except Exception:
        logger.exception("file_handler: failed to write failure ingestion_log")


def classify_and_save_state(
    *,
    persisted_path: Path,
    telegram_user_id: int,
    token: str,
    original_name: str | None,
    mime_type: str | None,
) -> tuple[str, str | None]:
    """Run the classifier and persist `awaiting_file_classification` state.

    Returns `(reply_text, category_or_none)`. When `category_or_none is None`,
    the reply is a rejection message (PdfImage / UnknownFile / BudgetExceeded)
    and no inline keyboard should be shown. The caller is responsible for
    sending the message and (for rejections) cleaning up.
    """
    try:
        with _engine_module.get_session() as session:
            try:
                result = classify_file(
                    path=persisted_path,
                    mime_type=mime_type,
                    original_name=original_name,
                    session=session,
                )
            except PdfImageError as exc:
                logger.warning("file_handler: PDF image rejected for {}", original_name)
                session.rollback()
                _record_failure(
                    persisted_path=persisted_path,
                    error_message=str(exc),
                )
                return pdf_image_rejected(), None
            except UnknownFileError as exc:
                logger.warning("file_handler: unknown file rejected for {}", original_name)
                session.rollback()
                _record_failure(
                    persisted_path=persisted_path,
                    error_message=str(exc),
                )
                return unknown_file(), None
            except BudgetExceededError as exc:
                logger.warning("file_handler: budget exceeded: {}", exc)
                session.rollback()
                _record_failure(
                    persisted_path=persisted_path,
                    error_message=f"budget exceeded: {exc}",
                )
                return (
                    budget_exceeded(spent=exc.current_spend, limit=exc.budget),
                    None,
                )

            category = result.category.value
            payload = encode_pending_state(
                kind="upload",
                step="awaiting_classification",
                token=token,
                extra={
                    "category": category,
                    "path": str(persisted_path),
                    "original_name": original_name,
                    "mime_type": mime_type,
                },
            )
            set_state(
                session,
                telegram_user_id,
                state=ConversationState.awaiting_file_classification,
                payload=payload,
            )
            session.commit()
            logger.info("file_handler: classified {} as {}", original_name, category)
            reply = confirm_classification(category=_category_label(category))
            return reply, category
    except Exception:
        logger.exception("file_handler: classification failed")
        raise


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """PTB entry point. Downloads the document, runs `classify_and_save_state`,
    and replies with the confirmation keyboard (or a rejection message)."""
    if not authorize_or_log(update):
        return
    message = update.effective_message
    if message is None or message.document is None:
        return
    user = update.effective_user
    if user is None:
        return

    doc = message.document
    logger.info(
        "file_handler: received document {} ({}) from {}",
        doc.file_name,
        doc.mime_type,
        user.id,
    )
    token = new_token()
    settings = get_settings()
    tmp_dir = Path(settings.data_dir) / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"{token}{Path(doc.file_name or '').suffix}"
    async with typing_indicator(update.effective_chat):
        try:
            try:
                file = await doc.get_file()
                await file.download_to_drive(custom_path=str(tmp_path))
            except TimedOut:
                logger.warning(
                    "file_handler: telegram download timed out for {} ({} bytes) from {}",
                    doc.file_name,
                    doc.file_size,
                    user.id,
                )
                await message.reply_text(download_timeout())
                return
            persisted = _persist_upload(
                src_path=tmp_path,
                telegram_user_id=user.id,
                token=token,
                original_name=doc.file_name,
            )
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

        # `classify_and_save_state` is sync (LLM HTTP call + DB writes).
        # Run it in a thread so the typing indicator's refresh task keeps
        # firing on the event loop instead of being starved.
        reply, category = await asyncio.to_thread(
            classify_and_save_state,
            persisted_path=persisted,
            telegram_user_id=user.id,
            token=token,
            original_name=doc.file_name,
            mime_type=doc.mime_type,
        )
    if category is None:
        await message.reply_text(reply)
        return
    await message.reply_text(
        reply,
        reply_markup=confirm_classification_keyboard(token),
        parse_mode="Markdown",
    )
