import io
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.ingestion.parsers import (
    ParsedTransaction,
    StatementParseError,
    StatementParseResult,
    parse_statement,
)
from polaris.llm import BudgetExceededError, StructuredOutputError


@pytest.fixture
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _llm_statement_output(*, bank_name: str | None, transactions: list[dict]) -> MagicMock:
    """Build a mock _LLMStatementOutput-like object.

    Each transaction mock supports attribute access matching the requested kwargs and a
    `model_dump()` method that returns a plain dict copy (used for `flagged.raw_line`).
    """
    out = MagicMock()
    out.bank_name = bank_name
    out.transactions = []
    for tx_kwargs in transactions:
        m = MagicMock(**tx_kwargs)
        m.model_dump = MagicMock(return_value=dict(tx_kwargs))
        out.transactions.append(m)
    return out


# -----------------------------------------------------------------------------
# Happy paths — CSV / PDF
# -----------------------------------------------------------------------------


def test_parse_csv_statement_minimal(tmp_path, integration_db_session):
    csv_path = tmp_path / "extrato.csv"
    csv_path.write_text(
        "data;histórico;valor;saldo\n"
        "2026-04-15;PIX recebido João;100,00;1100,00\n"
        "2026-04-16;Boleto Conta Luz;-150,00;950,00\n",
        encoding="utf-8",
    )
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15T00:00:00",
                "value": Decimal("100.00"),
                "description": "PIX recebido João",
                "raw_description": "PIX recebido João",
                "external_id": None,
                "pending": False,
            },
            {
                "occurred_at": "2026-04-16T00:00:00",
                "value": Decimal("-150.00"),
                "description": "Boleto Conta Luz",
                "raw_description": "Boleto Conta Luz",
                "external_id": None,
                "pending": False,
            },
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="extrato.csv",
            session=integration_db_session,
        )

    assert isinstance(result, StatementParseResult)
    assert len(result.transactions) == 2
    assert result.transactions[0].value == Decimal("100.00")
    assert result.transactions[0].occurred_at == datetime(2026, 4, 15, 0, 0, 0)
    assert result.transactions[1].value == Decimal("-150.00")
    assert result.flagged == []
    assert result.total_input_lines == 2


def test_parse_pdf_statement_via_pdftotext(integration_db_session):
    pdf_text = (
        "Extrato Nubank — Abril 2026\n"
        "15/04/2026  PIX recebido João  R$ 100,00\n"
        "16/04/2026  Boleto Conta Luz  -R$ 150,00\n"
    )
    llm_out = _llm_statement_output(
        bank_name="Nubank",
        transactions=[
            {
                "occurred_at": "2026-04-15T00:00:00",
                "value": Decimal("100.00"),
                "description": "PIX recebido João",
                "raw_description": "PIX recebido João  R$ 100,00",
                "external_id": "abc-123",
                "pending": False,
            },
            {
                "occurred_at": "2026-04-16T00:00:00",
                "value": Decimal("-150.00"),
                "description": "Boleto Conta Luz",
                "raw_description": "Boleto Conta Luz  -R$ 150,00",
                "external_id": "abc-456",
                "pending": False,
            },
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.statement.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.statement.llm_parse_statement",
            return_value=llm_out,
        ),
    ):
        result = parse_statement(
            path=Path("/x.pdf"),
            mime_type="application/pdf",
            original_name="extrato.pdf",
            session=integration_db_session,
        )

    assert result.bank_name == "Nubank"
    assert len(result.transactions) == 2
    assert result.transactions[0].external_id == "abc-123"


# -----------------------------------------------------------------------------
# Datetime handling
# -----------------------------------------------------------------------------


def test_parse_statement_only_date_uses_00_00(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("50.00"),
                "description": "Compra X",
                "raw_description": "Compra X",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert len(result.transactions) == 1
    assert result.transactions[0].occurred_at == datetime(2026, 4, 15, 0, 0, 0)


def test_parse_statement_full_datetime_preserves_time(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15T10:30:00",
                "value": Decimal("50.00"),
                "description": "Compra X",
                "raw_description": "Compra X",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions[0].occurred_at == datetime(2026, 4, 15, 10, 30, 0)


# -----------------------------------------------------------------------------
# Bank name resolution — LLM vs heuristic
# -----------------------------------------------------------------------------


def test_parse_statement_bank_name_via_heuristic_when_llm_null(
    tmp_path, integration_db_session
):
    csv_path = tmp_path / "extrato.csv"
    csv_path.write_text(
        "Extrato Nubank;abr/2026\n2026-04-15;PIX;100,00;\n", encoding="utf-8"
    )
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("100.00"),
                "description": "PIX",
                "raw_description": "PIX",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="extrato.csv",
            session=integration_db_session,
        )
    assert result.bank_name == "Nubank"


def test_parse_statement_bank_name_llm_overrides_heuristic(
    tmp_path, integration_db_session
):
    """LLM precedence: even when heuristic catches Nubank, the LLM's `Itaú` wins."""
    csv_path = tmp_path / "extrato.csv"
    csv_path.write_text(
        "Extrato Nubank parceiro\n2026-04-15;PIX;100,00\n", encoding="utf-8"
    )
    llm_out = _llm_statement_output(
        bank_name="Itaú",
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("100.00"),
                "description": "PIX",
                "raw_description": "PIX",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="extrato.csv",
            session=integration_db_session,
        )
    assert result.bank_name == "Itaú"


def test_parse_statement_bank_name_none_when_neither_detect(
    tmp_path, integration_db_session
):
    csv_path = tmp_path / "extrato.csv"
    csv_path.write_text("a;b;c\n2026-04-15;genérico;100,00\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("100.00"),
                "description": "Compra",
                "raw_description": "Compra",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.bank_name is None
    assert len(result.transactions) == 1


# -----------------------------------------------------------------------------
# external_id / pending
# -----------------------------------------------------------------------------


def test_parse_statement_external_id_when_provided(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("100.00"),
                "description": "Compra",
                "raw_description": "Compra",
                "external_id": "abc-123",
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions[0].external_id == "abc-123"


def test_parse_statement_external_id_empty_string_becomes_none(
    tmp_path, integration_db_session
):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("100.00"),
                "description": "Compra",
                "raw_description": "Compra",
                "external_id": "   ",
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions[0].external_id is None
    assert result.flagged == []


def test_parse_statement_pending_flag_preserved(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("-100.00"),
                "description": "Compra pendente",
                "raw_description": "Compra pendente",
                "external_id": None,
                "pending": True,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions[0].pending is True


# -----------------------------------------------------------------------------
# Local validation — flagged paths
# -----------------------------------------------------------------------------


def test_parse_statement_zero_value_flags_line(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("0"),
                "description": "Saldo zero",
                "raw_description": "Saldo zero",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions == []
    assert len(result.flagged) == 1
    assert result.flagged[0]["reason"] == "zero_value"


def test_parse_statement_invalid_value_flags_line(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": "not-a-number",
                "description": "Compra",
                "raw_description": "Compra",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions == []
    assert result.flagged[0]["reason"] == "invalid_value"


def test_parse_statement_invalid_datetime_flags_line(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "invalid",
                "value": Decimal("100.00"),
                "description": "Compra",
                "raw_description": "Compra",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions == []
    assert result.flagged[0]["reason"] == "invalid_datetime"


def test_parse_statement_empty_description_flags_line(tmp_path, integration_db_session):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("100.00"),
                "description": "   ",
                "raw_description": "(blank)",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.transactions == []
    assert result.flagged[0]["reason"] == "empty_description"


def test_parse_statement_negative_value_treated_as_outflow(
    tmp_path, integration_db_session
):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": Decimal("-50"),
                "description": "Boleto",
                "raw_description": "Boleto",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert len(result.transactions) == 1
    assert result.transactions[0].value == Decimal("-50")


def test_parse_statement_value_with_currency_prefix_coerced(
    tmp_path, integration_db_session
):
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    llm_out = _llm_statement_output(
        bank_name=None,
        transactions=[
            {
                "occurred_at": "2026-04-15",
                "value": "R$ 250,00",
                "description": "Compra",
                "raw_description": "Compra R$ 250,00",
                "external_id": None,
                "pending": False,
            }
        ],
    )
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        return_value=llm_out,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert len(result.transactions) == 1
    assert result.transactions[0].value == Decimal("250.00")


# -----------------------------------------------------------------------------
# Failure modes
# -----------------------------------------------------------------------------


def test_parse_statement_unsupported_extension_raises(tmp_path):
    bad = tmp_path / "x.ofx"
    bad.write_text("dummy", encoding="utf-8")
    with pytest.raises(StatementParseError, match="unsupported extension"):
        parse_statement(path=bad, mime_type=None, original_name="x.ofx")


def test_parse_statement_pdftotext_failure_raises():
    with patch(
        "polaris.ingestion.parsers.statement.extract_pdf_text",
        side_effect=RuntimeError("pdftotext not available or failed: boom"),
    ):
        with pytest.raises(StatementParseError, match="pdftotext failed"):
            parse_statement(
                path=Path("/x.pdf"), mime_type="application/pdf", original_name="x.pdf"
            )


def test_parse_statement_llm_propagates_structured_output_error(
    tmp_path, integration_db_session
):
    from pydantic import BaseModel

    class _Dummy(BaseModel):
        x: int = 0

    err = StructuredOutputError("x", attempts=3, last_error=None, schema=_Dummy)
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        side_effect=err,
    ):
        with pytest.raises(StructuredOutputError):
            parse_statement(
                path=csv_path,
                mime_type="text/csv",
                original_name="x.csv",
                session=integration_db_session,
            )


def test_parse_statement_llm_propagates_budget_exceeded(
    tmp_path, integration_db_session
):
    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    csv_path = tmp_path / "x.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")
    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        side_effect=err,
    ):
        with pytest.raises(BudgetExceededError):
            parse_statement(
                path=csv_path,
                mime_type="text/csv",
                original_name="x.csv",
                session=integration_db_session,
            )


# -----------------------------------------------------------------------------
# Truncation
# -----------------------------------------------------------------------------


def test_parse_statement_truncates_long_input(tmp_path, integration_db_session):
    """Texts longer than 40 000 chars are truncated by the LLM helper before send."""
    pdf_text = "X" * 50000

    def fake_llm_parse_statement(*, content, content_kind, original_name, bank_hint, session):
        return _llm_statement_output(bank_name=None, transactions=[])

    from polaris.ingestion.parsers import _statement_llm

    original_truncate = _statement_llm._truncate
    truncated_seen = {}

    def spy_truncate(text):
        result = original_truncate(text)
        truncated_seen["result"] = result
        return result

    with (
        patch(
            "polaris.ingestion.parsers.statement.extract_pdf_text",
            return_value=(pdf_text, 5),
        ),
        patch(
            "polaris.ingestion.parsers.statement.llm_parse_statement",
            side_effect=fake_llm_parse_statement,
        ),
        patch(
            "polaris.ingestion.parsers._statement_llm._truncate",
            side_effect=spy_truncate,
        ),
    ):
        truncated = _statement_llm._truncate(pdf_text)
        result = parse_statement(
            path=Path("/x.pdf"),
            mime_type="application/pdf",
            original_name="extrato.pdf",
            session=integration_db_session,
        )

    assert isinstance(result, StatementParseResult)
    assert len(truncated) <= 40000 + len("... [truncated]")
    assert "[truncated]" in truncated


# -----------------------------------------------------------------------------
# owns_session
# -----------------------------------------------------------------------------


def test_parse_statement_session_owned_locally_when_not_passed(tmp_path, cli_db):
    """When session=None, parse_statement opens its own session, allows the LLM
    helper to write a llm_usage row and commits before returning."""
    engine, _ = cli_db

    captured = {}

    def fake_llm_parse_statement(*, content, content_kind, original_name, bank_hint, session):
        captured["session"] = session
        record = LLMUsageModel(
            timestamp=datetime.now(timezone.utc),
            function_role="parser_statement",
            provider=LLMProvider.openai,
            model="gpt-4o-mini",
            input_tokens=10,
            output_tokens=5,
            latency_ms=42,
            cost_estimate=Decimal("0.0001"),
        )
        session.add(record)
        session.flush()
        return _llm_statement_output(bank_name=None, transactions=[])

    csv_path = tmp_path / "extrato.csv"
    csv_path.write_text("a;b\n1;2\n", encoding="utf-8")

    with patch(
        "polaris.ingestion.parsers.statement.llm_parse_statement",
        side_effect=fake_llm_parse_statement,
    ):
        result = parse_statement(
            path=csv_path,
            mime_type="text/csv",
            original_name="extrato.csv",
            session=None,
        )

    assert result.transactions == []
    assert isinstance(captured["session"], Session)

    with Session(engine) as fresh:
        count = fresh.scalar(select(func.count()).select_from(LLMUsageModel))
    assert count >= 1


# -----------------------------------------------------------------------------
# Result shape sanity
# -----------------------------------------------------------------------------


def test_parsed_transaction_is_pydantic_v2():
    tx = ParsedTransaction(
        occurred_at=datetime(2026, 4, 15),
        value=Decimal("100"),
        description="X",
        raw_description="X",
    )
    assert tx.value == Decimal("100")
    assert tx.external_id is None
    assert tx.pending is False
