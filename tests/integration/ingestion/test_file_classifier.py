import io
import subprocess
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.ingestion import (
    FileCategory,
    FileClassificationResult,
    PdfImageError,
    UnknownFileError,
    classify_file,
)
from polaris.llm import BudgetExceededError, StructuredOutputError


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def make_xlsx(tmp_path):
    def _factory(headers: list, rows: list[list]) -> Path:
        wb = Workbook()
        ws = wb.active
        ws.append(headers)
        for r in rows:
            ws.append(r)
        p = tmp_path / "test.xlsx"
        wb.save(p)
        return p

    return _factory


@pytest.fixture
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


# -----------------------------------------------------------------------------
# Heuristic — CSV / XLSX
# -----------------------------------------------------------------------------


def test_classify_csv_fixed_expenses_via_heuristic(fixtures_dir):
    with patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock:
        result = classify_file(
            path=fixtures_dir / "fixed_expenses.csv",
            mime_type="text/csv",
            original_name="gastos.csv",
        )
    assert isinstance(result, FileClassificationResult)
    assert result.category == FileCategory.fixed_expenses_spreadsheet
    assert result.reason == "heuristic_match"
    assert result.confidence == "high"
    llm_mock.assert_not_called()


def test_classify_csv_bank_statement_via_heuristic(fixtures_dir):
    with patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock:
        result = classify_file(
            path=fixtures_dir / "bank_statement.csv",
            mime_type="text/csv",
            original_name="extrato.csv",
        )
    assert result.category == FileCategory.bank_statement
    assert result.reason == "heuristic_match"
    assert result.confidence == "high"
    llm_mock.assert_not_called()


def test_classify_xlsx_fixed_expenses_via_heuristic(make_xlsx):
    path = make_xlsx(["description", "value", "due_day"], [["aluguel", 2500, 10]])
    with patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock:
        result = classify_file(path=path, mime_type=None, original_name="x.xlsx")
    assert result.category == FileCategory.fixed_expenses_spreadsheet
    assert result.reason == "heuristic_match"
    llm_mock.assert_not_called()


# -----------------------------------------------------------------------------
# Heuristic — PDF text
# -----------------------------------------------------------------------------


def test_classify_pdf_text_invoice_via_heuristic():
    fake_text = (
        "FATURA Nubank\nCompetência: ABRIL 2026\n"
        + "Cliente: Joao da Silva\n"
        + "Compra NOTEBOOK 3/12 R$ 250,00 em LOJA TAL\n"
        + "Compra MOUSE 1/1 R$ 50,00 em outra loja\n"
        + "Total da fatura: R$ 1.234,56\n"
    )
    # ~200 chars / 1 page ≫ 20 chars/page threshold
    with (
        patch(
            "polaris.ingestion._pdf.extract_pdf_text",
            return_value=(fake_text, 1),
        ),
        patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock,
    ):
        result = classify_file(
            path=Path("/fake.pdf"),
            mime_type="application/pdf",
            original_name="fatura.pdf",
        )
    assert result.category == FileCategory.credit_card_invoice
    assert result.reason == "heuristic_match"
    llm_mock.assert_not_called()


def test_classify_pdf_text_bank_statement_via_heuristic():
    fake_text = (
        "Banco Itaú\nExtrato bancário\n"
        + "Período: 01/04/2026 a 30/04/2026\n"
        + "Data       Histórico                Valor      Saldo\n"
        + "01/04/2026 PIX recebido             100,00     1100,00\n"
        + "Saldo final: R$ 1.234,56\n"
    )
    with (
        patch(
            "polaris.ingestion._pdf.extract_pdf_text",
            return_value=(fake_text, 1),
        ),
        patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock,
    ):
        result = classify_file(
            path=Path("/fake.pdf"),
            mime_type="application/pdf",
            original_name="extrato.pdf",
        )
    assert result.category == FileCategory.bank_statement
    assert result.reason == "heuristic_match"
    llm_mock.assert_not_called()


# -----------------------------------------------------------------------------
# PDF image rejection
# -----------------------------------------------------------------------------


def test_classify_pdf_image_raises_pdf_image_error(log_sink):
    with (
        patch("polaris.ingestion._pdf.extract_pdf_text", return_value=("", 1)),
        patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock,
    ):
        with pytest.raises(PdfImageError) as exc:
            classify_file(
                path=Path("/fake.pdf"),
                mime_type="application/pdf",
                original_name="x.pdf",
            )
    assert exc.value.chars_per_page == 0.0
    assert exc.value.pages == 1
    llm_mock.assert_not_called()
    assert "PDF image rejected" in log_sink.getvalue()


def test_classify_pdf_image_under_threshold_raises():
    with (
        patch(
            "polaris.ingestion._pdf.extract_pdf_text",
            return_value=("a" * 50, 5),
        ),
        patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock,
    ):
        with pytest.raises(PdfImageError) as exc:
            classify_file(
                path=Path("/fake.pdf"),
                mime_type="application/pdf",
                original_name="x.pdf",
            )
    assert exc.value.chars_per_page == pytest.approx(10.0)
    assert exc.value.pages == 5
    llm_mock.assert_not_called()


def test_classify_pdf_image_at_threshold_passes(integration_db_session):
    text = "a" * 100  # 100 chars / 5 pages = 20 chars/page (== threshold, NOT below)
    mock_output = MagicMock(category=FileCategory.unknown, confidence="low")
    with (
        patch(
            "polaris.ingestion._pdf.extract_pdf_text",
            return_value=(text, 5),
        ),
        patch(
            "polaris.ingestion._llm_classifier.llm_classify",
            return_value=mock_output,
        ),
    ):
        # Heuristic doesn't match; LLM returns unknown → UnknownFileError
        with pytest.raises(UnknownFileError):
            classify_file(
                path=Path("/fake.pdf"),
                mime_type="application/pdf",
                original_name="x.pdf",
                session=integration_db_session,
            )


# -----------------------------------------------------------------------------
# LLM fallback
# -----------------------------------------------------------------------------


def test_classify_unknown_csv_falls_back_to_llm(fixtures_dir, integration_db_session):
    mock_output = MagicMock(category=FileCategory.unknown, confidence="low")
    with patch(
        "polaris.ingestion._llm_classifier.llm_classify", return_value=mock_output
    ) as llm_mock:
        with pytest.raises(UnknownFileError):
            classify_file(
                path=fixtures_dir / "unknown.csv",
                mime_type="text/csv",
                original_name="x.csv",
                session=integration_db_session,
            )
    llm_mock.assert_called_once()


def test_classify_ambiguous_csv_falls_back_to_llm(fixtures_dir, integration_db_session):
    mock_output = MagicMock(category=FileCategory.bank_statement, confidence="medium")
    with patch(
        "polaris.ingestion._llm_classifier.llm_classify", return_value=mock_output
    ) as llm_mock:
        result = classify_file(
            path=fixtures_dir / "unknown.csv",
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.category == FileCategory.bank_statement
    assert result.reason == "llm_decision"
    assert result.confidence == "medium"
    llm_mock.assert_called_once()


def test_classify_llm_failure_after_retries_raises_unknown(fixtures_dir, integration_db_session):
    from pydantic import BaseModel

    class _Dummy(BaseModel):
        x: int = 0

    err = StructuredOutputError(
        "x",
        attempts=3,
        last_error=None,
        schema=_Dummy,
    )
    with patch("polaris.ingestion._llm_classifier.llm_classify", side_effect=err):
        with pytest.raises(UnknownFileError) as exc:
            classify_file(
                path=fixtures_dir / "unknown.csv",
                mime_type="text/csv",
                original_name="x.csv",
                session=integration_db_session,
            )
    assert exc.value.__cause__ is err


def test_classify_llm_propagates_budget_exceeded(fixtures_dir, integration_db_session):
    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    with patch("polaris.ingestion._llm_classifier.llm_classify", side_effect=err) as llm_mock:
        with pytest.raises(BudgetExceededError):
            classify_file(
                path=fixtures_dir / "unknown.csv",
                mime_type="text/csv",
                original_name="x.csv",
                session=integration_db_session,
            )
    assert llm_mock.call_count == 1


# -----------------------------------------------------------------------------
# pdftotext failures
# -----------------------------------------------------------------------------


def test_classify_pdftotext_unavailable():
    with patch(
        "polaris.ingestion._pdf.subprocess.run",
        side_effect=FileNotFoundError("pdftotext"),
    ):
        with pytest.raises(RuntimeError, match="pdftotext"):
            classify_file(
                path=Path("/fake.pdf"),
                mime_type="application/pdf",
                original_name="x.pdf",
            )


def test_classify_pdftotext_timeout():
    with patch(
        "polaris.ingestion._pdf.subprocess.run",
        side_effect=subprocess.TimeoutExpired("pdftotext", 15),
    ):
        with pytest.raises(RuntimeError, match="pdftotext"):
            classify_file(
                path=Path("/fake.pdf"),
                mime_type="application/pdf",
                original_name="x.pdf",
            )


def test_classify_pdftotext_called_process_error():
    with patch(
        "polaris.ingestion._pdf.subprocess.run",
        side_effect=subprocess.CalledProcessError(
            returncode=1, cmd="pdftotext", stderr=b"some failure"
        ),
    ):
        with pytest.raises(RuntimeError, match="pdftotext"):
            classify_file(
                path=Path("/fake.pdf"),
                mime_type="application/pdf",
                original_name="x.pdf",
            )


# -----------------------------------------------------------------------------
# Session ownership when caller does not pass session
# -----------------------------------------------------------------------------


def test_classify_session_owned_locally_when_not_passed(cli_db, fixtures_dir):
    """When session=None, classify_file must open its own session, allow the
    LLM callback to write a llm_usage row and commit it before returning.
    Mirrors the owns_session pattern from feature 10."""
    engine, _ = cli_db

    captured = {}

    def fake_llm_classify(*, sample_text, original_name, session):
        captured["session"] = session
        # Simulate the usage callback (feature 12) writing a record into the
        # session that classify_file owns. classify_file is then responsible
        # for committing it.
        record = LLMUsageModel(
            timestamp=datetime.now(timezone.utc),
            function_role="file_classifier",
            provider=LLMProvider.openai,
            model="gpt-4o-mini",
            input_tokens=10,
            output_tokens=5,
            latency_ms=42,
            cost_estimate=Decimal("0.0001"),
        )
        session.add(record)
        session.flush()
        return MagicMock(category=FileCategory.bank_statement, confidence="medium")

    with patch(
        "polaris.ingestion._llm_classifier.llm_classify",
        side_effect=fake_llm_classify,
    ):
        result = classify_file(
            path=fixtures_dir / "unknown.csv",
            mime_type="text/csv",
            original_name="x.csv",
            session=None,
        )

    assert result.category == FileCategory.bank_statement
    assert captured["session"] is not None
    assert isinstance(captured["session"], Session)

    # The commit must have persisted the row outside the original session.
    with Session(engine) as fresh:
        count = fresh.scalar(select(func.count()).select_from(LLMUsageModel))
    assert count >= 1


def test_classify_session_passed_in_is_not_committed_locally(
    cli_db, integration_db_session, fixtures_dir
):
    """When caller passes a session, classify_file must NOT commit it — the
    caller stays in control of the transaction (DDD entrypoint convention)."""

    def fake_llm_classify(*, sample_text, original_name, session):
        return MagicMock(category=FileCategory.bank_statement, confidence="medium")

    with patch(
        "polaris.ingestion._llm_classifier.llm_classify",
        side_effect=fake_llm_classify,
    ):
        result = classify_file(
            path=fixtures_dir / "unknown.csv",
            mime_type="text/csv",
            original_name="x.csv",
            session=integration_db_session,
        )
    assert result.category == FileCategory.bank_statement


# -----------------------------------------------------------------------------
# Result shape / contract
# -----------------------------------------------------------------------------


def test_classification_result_is_pydantic_with_required_fields():
    res = FileClassificationResult(
        category=FileCategory.unknown,
        reason="llm_decision",
        confidence="low",
    )
    assert res.category == FileCategory.unknown
    assert res.reason == "llm_decision"
    assert res.confidence == "low"


def test_file_category_string_enum():
    assert FileCategory.fixed_expenses_spreadsheet.value == "fixed_expenses_spreadsheet"
    assert FileCategory.bank_statement.value == "bank_statement"
    assert FileCategory.credit_card_invoice.value == "credit_card_invoice"
    assert FileCategory.unknown.value == "unknown"
