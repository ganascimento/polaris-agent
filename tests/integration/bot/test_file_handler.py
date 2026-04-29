"""Integration tests for the upload pipeline helpers.

The PTB entry points (`handle_document`, `handle_callback`) are thin async
wrappers around the helpers tested here — `classify_and_save_state`,
`confirm_classification`, and `resolve_choice`. Testing the helpers directly
exercises the same logic without mocking the full Telegram Update/Bot stack.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from polaris.bot.handlers._payload import new_token
from polaris.bot.handlers.callback_handler import (
    confirm_classification,
    handle_callback,
    resolve_choice,
)
from polaris.bot.handlers.file_handler import classify_and_save_state
from polaris.db import engine as _engine_module
from polaris.db.enums import ConversationState
from polaris.db.models.bank_transaction import BankTransactionModel
from polaris.db.models.conversation_session import ConversationSessionModel
from polaris.db.models.fixed_expense_template import FixedExpenseTemplateModel


def get_session():
    """Late-binding wrapper so `cli_db`'s `monkeypatch.setattr` of
    `polaris.db.engine.get_session` reaches this call site."""
    return _engine_module.get_session()


pytestmark = pytest.mark.usefixtures("cli_db")


def _write_csv(tmp_path: Path) -> Path:
    p = tmp_path / "gastos.csv"
    p.write_text(
        "descricao;valor;dia\nAluguel;2500;10\nInternet;100;15\n",
        encoding="utf-8",
    )
    return p


def _patch_classifier(monkeypatch, category: str) -> None:
    """Stub `classify_file` to return the requested category without LLM."""
    from polaris.ingestion.file_classifier import (
        FileCategory,
        FileClassificationResult,
    )

    def fake_classify(*, path, mime_type, original_name, session=None):
        return FileClassificationResult(
            category=FileCategory(category),
            reason="heuristic_match",
            confidence="high",
        )

    monkeypatch.setattr(
        "polaris.bot.handlers.file_handler.classify_file", fake_classify
    )


def _patch_spreadsheet_parser(monkeypatch, rows) -> None:
    from polaris.ingestion.parsers.spreadsheet import SpreadsheetParseResult

    def fake_parse(*, path, original_name, session=None):
        return SpreadsheetParseResult(
            rows=rows, flagged=[], total_input_rows=len(rows)
        )

    monkeypatch.setattr(
        "polaris.bot.handlers.callback_handler.parse_spreadsheet", fake_parse
    )


# ── classify_and_save_state ──────────────────────────────────────────────


def test_classify_saves_awaiting_state(tmp_path: Path, monkeypatch):
    _patch_classifier(monkeypatch, "fixed_expenses_spreadsheet")
    csv = _write_csv(tmp_path)
    token = new_token()
    reply, category = classify_and_save_state(
        persisted_path=csv,
        telegram_user_id=42,
        token=token,
        original_name="gastos.csv",
        mime_type="text/csv",
    )
    assert "planilha" in reply.lower()
    assert category == "fixed_expenses_spreadsheet"

    with get_session() as session:
        row = session.get(ConversationSessionModel, 42)
        assert row is not None
        assert row.state == ConversationState.awaiting_file_classification
        assert row.state_payload["token"] == token
        assert row.state_payload["extra"]["category"] == "fixed_expenses_spreadsheet"


def test_classify_pdf_image_returns_friendly_message(tmp_path, monkeypatch):
    from polaris.ingestion.file_classifier import PdfImageError

    def fake_classify(*, path, mime_type, original_name, session=None):
        raise PdfImageError(chars_per_page=2.0, pages=4)

    monkeypatch.setattr(
        "polaris.bot.handlers.file_handler.classify_file", fake_classify
    )

    csv = _write_csv(tmp_path)
    reply, category = classify_and_save_state(
        persisted_path=csv,
        telegram_user_id=42,
        token=new_token(),
        original_name="scan.pdf",
        mime_type="application/pdf",
    )
    assert category is None
    assert "imagem" in reply.lower()


def test_classify_unknown_file_returns_friendly_message(tmp_path, monkeypatch):
    from polaris.ingestion.file_classifier import UnknownFileError

    def fake_classify(*, path, mime_type, original_name, session=None):
        raise UnknownFileError("LLM gave up")

    monkeypatch.setattr(
        "polaris.bot.handlers.file_handler.classify_file", fake_classify
    )

    csv = _write_csv(tmp_path)
    reply, category = classify_and_save_state(
        persisted_path=csv,
        telegram_user_id=42,
        token=new_token(),
        original_name="random.xyz",
        mime_type=None,
    )
    assert category is None
    assert "identificar" in reply.lower()


# ── confirm_classification (spreadsheet) ─────────────────────────────────


def test_confirm_spreadsheet_persists_and_resets(tmp_path, monkeypatch):
    from polaris.ingestion.parsers.spreadsheet import ParsedFixedExpenseRow

    rows = [
        ParsedFixedExpenseRow(
            description="Aluguel",
            due_day=10,
            value=Decimal("2500"),
            raw_row={},
        )
    ]
    _patch_spreadsheet_parser(monkeypatch, rows)

    csv = _write_csv(tmp_path)
    payload = {
        "kind": "upload",
        "step": "awaiting_classification",
        "token": new_token(),
        "extra": {
            "category": "fixed_expenses_spreadsheet",
            "path": str(csv),
            "original_name": "gastos.csv",
            "mime_type": "text/csv",
        },
    }

    with get_session() as session:
        from polaris.conversation import set_state

        set_state(
            session,
            42,
            state=ConversationState.awaiting_file_classification,
            payload=payload,
        )
        session.commit()

    with get_session() as session:
        reply, candidates = confirm_classification(
            session, telegram_user_id=42, payload=payload
        )
        session.commit()

    assert candidates is None
    assert "criados" in reply

    with get_session() as session:
        templates = session.scalars(select(FixedExpenseTemplateModel)).all()
        assert len(templates) == 1
        assert templates[0].description == "Aluguel"
        row = session.get(ConversationSessionModel, 42)
        assert row.state == ConversationState.idle


def test_confirm_spreadsheet_with_pending_does_not_finalise(tmp_path, monkeypatch):
    """When apply produces pending_questions, state moves to
    `awaiting_confirmation` and the resolved candidates flow back to the
    caller for keyboard rendering."""
    from polaris.ingestion.parsers.spreadsheet import ParsedFixedExpenseRow

    # Pre-seed two templates that the planner will treat as ambiguous.
    with get_session() as session:
        from polaris.db.enums import ExpenseKind
        from polaris.expenses.domain.fixed_expense_template import (
            FixedExpenseTemplate,
        )
        from polaris.expenses.repository import FixedExpenseTemplateRepository

        repo = FixedExpenseTemplateRepository(session)
        for desc in ("Internet residencial", "Internet pacote pro"):
            repo.upsert(
                FixedExpenseTemplate(
                    id=None,
                    description=desc,
                    category="other",
                    due_day=5,
                    default_value=Decimal("100"),
                    kind=ExpenseKind.recurring,
                    subscription_subcategory=None,
                    commitment_id=None,
                    active=True,
                    created_at=None,
                    disabled_at=None,
                    ingestion_id=None,
                )
            )
        session.commit()

    rows = [
        ParsedFixedExpenseRow(
            description="Internet",
            due_day=5,
            value=Decimal("150"),
            raw_row={},
        )
    ]
    _patch_spreadsheet_parser(monkeypatch, rows)

    # Embedder that creates ambiguity between the two seeded templates.
    class AmbiguousEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            mapping = {
                "Internet": [1.0, 0.0],
                "Internet residencial": [0.78, 0.6258],
                "Internet pacote pro": [0.76, 0.6499],
            }
            return [mapping[t] for t in texts]

    monkeypatch.setattr(
        "polaris.expenses.service.HashingEmbedder",
        lambda: AmbiguousEmbedder(),
    )

    csv = _write_csv(tmp_path)
    payload = {
        "kind": "upload",
        "step": "awaiting_classification",
        "token": new_token(),
        "extra": {
            "category": "fixed_expenses_spreadsheet",
            "path": str(csv),
            "original_name": "gastos.csv",
            "mime_type": "text/csv",
        },
    }

    with get_session() as session:
        reply, candidates = confirm_classification(
            session, telegram_user_id=42, payload=payload
        )
        session.commit()

    assert candidates is not None
    assert len(candidates) == 2

    with get_session() as session:
        row = session.get(ConversationSessionModel, 42)
        assert row.state == ConversationState.awaiting_confirmation
        assert row.state_payload["extra"]["pending_kind"] == "delta_ambiguous"


@pytest.mark.asyncio
async def test_handle_callback_uses_updated_payload_for_resolution_keyboard(monkeypatch):
    token = new_token()
    initial_payload = {
        "kind": "upload",
        "step": "awaiting_classification",
        "token": token,
        "extra": {
            "category": "credit_card_invoice",
            "path": "invoice.pdf",
            "original_name": "invoice.pdf",
            "mime_type": "application/pdf",
        },
    }
    pending_payload = {
        "kind": "upload",
        "step": "awaiting_resolve",
        "token": token,
        "extra": {
            **initial_payload["extra"],
            "pending_kind": "card_resolution",
            "candidates": [{"id": "card-1", "label": "Card 1"}],
        },
    }

    with get_session() as session:
        from polaris.conversation import set_state

        set_state(
            session,
            42,
            state=ConversationState.awaiting_file_classification,
            payload=initial_payload,
        )
        session.commit()

    def fake_confirm(session, *, telegram_user_id, payload):
        from polaris.conversation import set_state

        set_state(
            session,
            telegram_user_id,
            state=ConversationState.awaiting_confirmation,
            payload=pending_payload,
        )
        return "Escolha o cartão", [{"id": "card-1", "label": "Card 1"}]

    monkeypatch.setattr(
        "polaris.bot.handlers.callback_handler.confirm_classification",
        fake_confirm,
    )
    query = MagicMock()
    query.data = f"confirm:{token}:yes"
    query.from_user.id = 42
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    update = MagicMock()
    update.callback_query = query

    await handle_callback(update, MagicMock())

    markup = query.edit_message_text.await_args.kwargs["reply_markup"]
    labels = [
        button.text
        for row in markup.inline_keyboard
        for button in row
    ]
    assert "➕ Cadastrar novo cartão" in labels


# ── resolve_choice (delta_ambiguous → pick_match) ────────────────────────


def test_resolve_delta_ambiguous_pick_match_updates_template(tmp_path, monkeypatch):
    from polaris.db.enums import ExpenseKind
    from polaris.expenses.domain.fixed_expense_template import (
        FixedExpenseTemplate,
    )
    from polaris.expenses.repository import FixedExpenseTemplateRepository

    with get_session() as session:
        repo = FixedExpenseTemplateRepository(session)
        repo.upsert(
            FixedExpenseTemplate(
                id=None,
                description="Internet residencial",
                category="other",
                due_day=5,
                default_value=Decimal("100"),
                kind=ExpenseKind.recurring,
                subscription_subcategory=None,
                commitment_id=None,
                active=True,
                created_at=None,
                disabled_at=None,
                ingestion_id=None,
            )
        )
        session.commit()

    payload = {
        "kind": "upload",
        "step": "awaiting_resolve",
        "token": new_token(),
        "extra": {
            "pending_kind": "delta_ambiguous",
            "candidates": [
                {"id": "Internet residencial", "label": "Internet residencial"},
            ],
            "parsed_row": {
                "description": "Internet",
                "due_day": 5,
                "value": "200",
            },
        },
    }

    with get_session() as session:
        reply = resolve_choice(
            session,
            telegram_user_id=42,
            payload=payload,
            kind="pick_match",
            choice="0",
        )
        session.commit()
    assert "atualizado" in reply

    with get_session() as session:
        row = session.scalar(
            select(FixedExpenseTemplateModel).where(
                FixedExpenseTemplateModel.description == "Internet residencial"
            )
        )
        assert row.default_value == Decimal("200")


def test_resolve_delta_ambiguous_create_new_inserts_template(tmp_path):
    payload = {
        "kind": "upload",
        "step": "awaiting_resolve",
        "token": new_token(),
        "extra": {
            "pending_kind": "delta_ambiguous",
            "candidates": [],
            "parsed_row": {
                "description": "Internet nova",
                "due_day": 5,
                "value": "180",
            },
        },
    }

    with get_session() as session:
        reply = resolve_choice(
            session,
            telegram_user_id=42,
            payload=payload,
            kind="create_new",
            choice="new",
        )
        session.commit()
    assert "criado" in reply

    with get_session() as session:
        row = session.scalar(
            select(FixedExpenseTemplateModel).where(
                FixedExpenseTemplateModel.description == "Internet nova"
            )
        )
        assert row is not None
        assert row.default_value == Decimal("180")


# ── statement resolve (pick_match) ───────────────────────────────────────


def test_resolve_statement_pick_match_assigns_entry(tmp_path):
    from datetime import date
    from uuid import uuid4

    from polaris.db.enums import IngestionStatus
    from polaris.db.models.fixed_expense_entry import FixedExpenseEntryModel
    from polaris.db.models.ingestion_log import IngestionLogModel

    with get_session() as session:
        ingestion_id = str(uuid4())
        session.add(
            IngestionLogModel(
                id=ingestion_id,
                uploaded_file_ref="x",
                llm_model="m",
                raw_llm_response="",
                validation_status=IngestionStatus.ok,
            )
        )
        entry_id = str(uuid4())
        session.add(
            FixedExpenseEntryModel(
                id=entry_id,
                template_id=None,
                reference_month="2026-04",
                description="Aluguel",
                category="other",
                due_date=date(2026, 4, 28),
                value=Decimal("1800"),
                paid=False,
            )
        )
        bank_tx_id = str(uuid4())
        session.add(
            BankTransactionModel(
                id=bank_tx_id,
                occurred_at=datetime(2026, 4, 27, tzinfo=UTC),
                value=Decimal("-1800"),
                description="Pagamento aluguel",
                raw_description="PAG ALUGUEL",
                category="other",
                external_id=None,
                entry_id=None,
                ingestion_id=ingestion_id,
            )
        )
        session.commit()

    payload = {
        "kind": "upload",
        "step": "awaiting_resolve",
        "token": new_token(),
        "extra": {
            "pending_kind": "statement_ambiguous",
            "candidates": [{"id": entry_id, "label": "Aluguel"}],
            "bank_transaction_id": bank_tx_id,
        },
    }

    with get_session() as session:
        reply = resolve_choice(
            session,
            telegram_user_id=42,
            payload=payload,
            kind="pick_match",
            choice="0",
        )
        session.commit()
    assert "ligada" in reply

    with get_session() as session:
        tx = session.get(BankTransactionModel, bank_tx_id)
        assert tx.entry_id == entry_id
        entry = session.get(FixedExpenseEntryModel, entry_id)
        assert entry.paid is True
