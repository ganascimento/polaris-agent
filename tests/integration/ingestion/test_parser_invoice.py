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
    InvoiceParseError,
    InvoiceParseResult,
    ParsedInvoiceHeader,
    ParsedInvoiceLine,
    parse_invoice,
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


def _llm_invoice_output(*, header: dict, lines: list[dict]) -> MagicMock:
    """Build a mock _LLMInvoiceOutput-like object.

    Each line mock exposes attribute access matching the requested kwargs and a
    `model_dump()` method that returns a plain dict copy (used by the parser to
    build `flagged.raw_line` payloads).
    """
    out = MagicMock()
    out.header = MagicMock(**header)
    # Force header attributes to None when not supplied (so AttributeError is
    # not triggered; MagicMock auto-creates child mocks otherwise).
    for attr in (
        "last_four_digits",
        "reference_month",
        "closing_date",
        "due_date",
        "total_value",
    ):
        if attr not in header:
            setattr(out.header, attr, None)
    out.lines = []
    for line_kwargs in lines:
        m = MagicMock(**line_kwargs)
        m.model_dump = MagicMock(return_value=dict(line_kwargs))
        out.lines.append(m)
    return out


# -----------------------------------------------------------------------------
# Happy path
# -----------------------------------------------------------------------------


def test_parse_invoice_minimal_via_llm(integration_db_session):
    pdf_text = (
        "FATURA NUBANK final 1234\n"
        "Vencimento 15/05/2026 Fechamento 08/05/2026\n"
        "NOTEBOOK 03/12 R$ 250,00\n"
        "Total R$ 250,00\n"
    )
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": "2026-05-08",
            "due_date": "2026-05-15",
            "total_value": Decimal("250.00"),
        },
        lines=[
            {
                "description": "NOTEBOOK",
                "value": Decimal("250.00"),
                "installment_current": 3,
                "installments_total": 12,
                "last_installment_month": "2027-02",
                "raw_description": "NOTEBOOK 03/12 R$ 250,00",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )

    assert isinstance(result, InvoiceParseResult)
    assert result.header.last_four_digits == "1234"
    assert result.header.reference_month == "2026-05"
    assert result.header.closing_date == date(2026, 5, 8)
    assert result.header.due_date == date(2026, 5, 15)
    assert result.header.total_value == Decimal("250.00")
    assert len(result.lines) == 1
    assert result.lines[0].description == "NOTEBOOK"
    assert result.lines[0].value == Decimal("250.00")
    assert result.lines[0].installment_current == 3
    assert result.lines[0].installments_total == 12
    assert result.lines[0].last_installment_month == "2027-02"
    assert result.flagged == []
    assert result.total_input_lines == 1


# -----------------------------------------------------------------------------
# last_four_digits — heuristic vs LLM precedence
# -----------------------------------------------------------------------------


def test_parse_invoice_last_four_digits_via_heuristic_only(integration_db_session):
    pdf_text = "FATURA final 4242\nVencimento 10/06/2026 Fechamento 03/06/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": None,
            "reference_month": "2026-06",
            "closing_date": "2026-06-03",
            "due_date": "2026-06-10",
            "total_value": None,
        },
        lines=[],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.header.last_four_digits == "4242"


def test_parse_invoice_last_four_digits_heuristic_overrides_llm_when_heuristic_present(
    integration_db_session, log_sink
):
    pdf_text = "FATURA final 4242\nVencimento 10/06/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "9999",
            "reference_month": "2026-06",
            "closing_date": None,
            "due_date": "2026-06-10",
            "total_value": None,
        },
        lines=[],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.header.last_four_digits == "4242"
    out = log_sink.getvalue()
    assert "WARNING" in out
    assert "last_four mismatch" in out


def test_parse_invoice_last_four_digits_no_match(integration_db_session):
    pdf_text = "FATURA do mês\nVencimento 10/06/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": None,
            "reference_month": "2026-06",
            "closing_date": None,
            "due_date": "2026-06-10",
            "total_value": None,
        },
        lines=[],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.header.last_four_digits is None


# -----------------------------------------------------------------------------
# Lines — local validation
# -----------------------------------------------------------------------------


def test_parse_invoice_at_sight_purchase_normalizes_to_1_of_1(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": "2026-05-08",
            "due_date": "2026-05-15",
            "total_value": Decimal("100.00"),
        },
        lines=[
            {
                "description": "PADARIA",
                "value": Decimal("100.00"),
                "installment_current": 1,
                "installments_total": 1,
                "last_installment_month": "2026-05",
                "raw_description": "PADARIA R$ 100,00",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert len(result.lines) == 1
    assert result.lines[0].installment_current == 1
    assert result.lines[0].installments_total == 1
    assert result.flagged == []


def test_parse_invoice_invalid_installment_current_flags_line(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": None,
            "due_date": "2026-05-15",
            "total_value": None,
        },
        lines=[
            {
                "description": "FOO",
                "value": Decimal("100"),
                "installment_current": 3,
                "installments_total": 2,
                "last_installment_month": "2026-04",
                "raw_description": "FOO 3/2",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.lines == []
    assert len(result.flagged) == 1
    assert result.flagged[0]["reason"] == "invalid_installment"


def test_parse_invoice_invalid_installments_total_flags_line(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": None,
            "due_date": "2026-05-15",
            "total_value": None,
        },
        lines=[
            {
                "description": "BAR",
                "value": Decimal("50"),
                "installment_current": 1,
                "installments_total": 0,
                "last_installment_month": "2026-05",
                "raw_description": "BAR",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.lines == []
    assert len(result.flagged) == 1
    assert result.flagged[0]["reason"] == "invalid_installments_total"


def test_parse_invoice_inconsistent_last_installment_flags_line(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": None,
            "due_date": "2026-05-15",
            "total_value": None,
        },
        lines=[
            {
                "description": "NOTEBOOK",
                "value": Decimal("250"),
                "installment_current": 3,
                "installments_total": 12,
                # Expected: 2026-05 + (12-3)=9 months → 2027-02. Actual: 2030-01
                "last_installment_month": "2030-01",
                "raw_description": "NOTEBOOK 03/12",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.lines == []
    assert len(result.flagged) == 1
    assert result.flagged[0]["reason"] == "inconsistent_last_installment"


def test_parse_invoice_value_with_currency_prefix_coerced(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": None,
            "due_date": "2026-05-15",
            "total_value": None,
        },
        lines=[
            {
                "description": "ITEM",
                "value": "R$ 250,00",
                "installment_current": 1,
                "installments_total": 1,
                "last_installment_month": "2026-05",
                "raw_description": "ITEM R$ 250,00",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert len(result.lines) == 1
    assert result.lines[0].value == Decimal("250.00")
    assert result.flagged == []


def test_parse_invoice_negative_value_flags_line(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": None,
            "due_date": "2026-05-15",
            "total_value": None,
        },
        lines=[
            {
                "description": "ITEM",
                "value": Decimal("-100"),
                "installment_current": 1,
                "installments_total": 1,
                "last_installment_month": "2026-05",
                "raw_description": "ITEM",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.lines == []
    assert result.flagged[0]["reason"] == "invalid_value"


def test_parse_invoice_empty_description_flags_line(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": None,
            "due_date": "2026-05-15",
            "total_value": None,
        },
        lines=[
            {
                "description": "   ",
                "value": Decimal("100"),
                "installment_current": 1,
                "installments_total": 1,
                "last_installment_month": "2026-05",
                "raw_description": "(blank)",
            }
        ],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.lines == []
    assert result.flagged[0]["reason"] == "empty_description"


def test_parse_invoice_empty_lines_returns_zero_lines(integration_db_session):
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    llm_out = _llm_invoice_output(
        header={
            "last_four_digits": "1234",
            "reference_month": "2026-05",
            "closing_date": "2026-05-08",
            "due_date": "2026-05-15",
            "total_value": Decimal("0"),
        },
        lines=[],
    )
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            return_value=llm_out,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )
    assert result.lines == []
    assert result.flagged == []
    assert result.total_input_lines == 0
    assert result.header.last_four_digits == "1234"
    assert result.header.reference_month == "2026-05"


# -----------------------------------------------------------------------------
# Failure modes
# -----------------------------------------------------------------------------


def test_parse_invoice_pdftotext_failure_raises():
    with patch(
        "polaris.ingestion.parsers.invoice.extract_pdf_text",
        side_effect=RuntimeError("pdftotext not available or failed: boom"),
    ):
        with pytest.raises(InvoiceParseError, match="pdftotext failed"):
            parse_invoice(path=Path("/x.pdf"), original_name="fatura.pdf")


def test_parse_invoice_llm_propagates_structured_output_error(integration_db_session):
    from pydantic import BaseModel

    class _Dummy(BaseModel):
        x: int = 0

    err = StructuredOutputError("x", attempts=3, last_error=None, schema=_Dummy)
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            side_effect=err,
        ),
    ):
        with pytest.raises(StructuredOutputError):
            parse_invoice(
                path=Path("/x.pdf"),
                original_name="fatura.pdf",
                session=integration_db_session,
            )


def test_parse_invoice_llm_propagates_budget_exceeded(integration_db_session):
    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            side_effect=err,
        ),
    ):
        with pytest.raises(BudgetExceededError):
            parse_invoice(
                path=Path("/x.pdf"),
                original_name="fatura.pdf",
                session=integration_db_session,
            )


# -----------------------------------------------------------------------------
# PDF text truncation
# -----------------------------------------------------------------------------


def test_parse_invoice_truncates_long_pdf_text(integration_db_session):
    pdf_text = "X" * 50000 + "\nVencimento 15/05/2026 final 1234\n"
    captured = {}

    def fake_llm_parse_invoice(*, pdf_text, original_name, session):
        captured["pdf_text"] = pdf_text
        return _llm_invoice_output(
            header={
                "last_four_digits": "1234",
                "reference_month": "2026-05",
                "closing_date": None,
                "due_date": None,
                "total_value": None,
            },
            lines=[],
        )

    # Patch directly inside the LLM module to inspect the truncated payload.
    from polaris.ingestion.parsers import _invoice_llm

    original_truncate = _invoice_llm._truncate
    seen_truncated_text = {}

    def spy_truncate(text):
        result = original_truncate(text)
        seen_truncated_text["result"] = result
        return result

    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 5),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            side_effect=fake_llm_parse_invoice,
        ),
        patch(
            "polaris.ingestion.parsers._invoice_llm._truncate",
            side_effect=spy_truncate,
        ),
    ):
        # Call through the LLM helper as well by invoking the spy directly to
        # confirm the truncation contract.
        truncated = _invoice_llm._truncate(pdf_text)
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=integration_db_session,
        )

    assert isinstance(result, InvoiceParseResult)
    assert len(truncated) <= 30000 + len("... [truncated]")
    assert "[truncated]" in truncated


# -----------------------------------------------------------------------------
# owns_session
# -----------------------------------------------------------------------------


def test_parse_invoice_session_owned_locally_when_not_passed(cli_db):
    """When session=None, parse_invoice opens its own session, allows the LLM
    helper to write a llm_usage row and commits before returning."""
    engine, _ = cli_db

    captured = {}

    def fake_llm_parse_invoice(*, pdf_text, original_name, session):
        captured["session"] = session
        record = LLMUsageModel(
            timestamp=datetime.now(timezone.utc),
            function_role="parser_invoice",
            provider=LLMProvider.openai,
            model="gpt-4o-mini",
            input_tokens=10,
            output_tokens=5,
            latency_ms=42,
            cost_estimate=Decimal("0.0001"),
        )
        session.add(record)
        session.flush()
        return _llm_invoice_output(
            header={
                "last_four_digits": "1234",
                "reference_month": "2026-05",
                "closing_date": None,
                "due_date": None,
                "total_value": None,
            },
            lines=[],
        )

    pdf_text = "FATURA final 1234\nVencimento 15/05/2026\n"
    with (
        patch(
            "polaris.ingestion.parsers.invoice.extract_pdf_text",
            return_value=(pdf_text, 1),
        ),
        patch(
            "polaris.ingestion.parsers.invoice.llm_parse_invoice",
            side_effect=fake_llm_parse_invoice,
        ),
    ):
        result = parse_invoice(
            path=Path("/x.pdf"),
            original_name="fatura.pdf",
            session=None,
        )

    assert result.lines == []
    assert isinstance(captured["session"], Session)

    with Session(engine) as fresh:
        count = fresh.scalar(select(func.count()).select_from(LLMUsageModel))
    assert count >= 1


# -----------------------------------------------------------------------------
# Result shape sanity
# -----------------------------------------------------------------------------


def test_parsed_invoice_line_is_pydantic_v2():
    line = ParsedInvoiceLine(
        description="ITEM",
        value=Decimal("100"),
        installment_current=1,
        installments_total=1,
        last_installment_month="2026-05",
        raw_description="ITEM",
    )
    assert line.description == "ITEM"
    assert line.value == Decimal("100")


def test_parsed_invoice_header_defaults():
    h = ParsedInvoiceHeader()
    assert h.last_four_digits is None
    assert h.reference_month is None
    assert h.closing_date is None
    assert h.due_date is None
    assert h.total_value is None
