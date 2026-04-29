import io
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from loguru import logger
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from polaris.db.enums import LLMProvider
from polaris.db.models.llm_usage import LLMUsageModel
from polaris.ingestion.parsers import (
    ParsedFixedExpenseRow,
    SpreadsheetParseError,
    SpreadsheetParseResult,
    parse_spreadsheet,
)
from polaris.ingestion.parsers._spreadsheet_io import dataframe_to_sample
from polaris.llm import BudgetExceededError, StructuredOutputError


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "parser_fixtures"


@pytest.fixture
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _llm_output(rows: list[dict]) -> MagicMock:
    """Build a mock _LLMParseOutput-like object whose .rows iterable yields
    objects with attributes matching the requested kwargs."""
    out = MagicMock()
    out.rows = [MagicMock(**r) for r in rows]
    # Each mock row needs a model_dump() method returning a dict of its kwargs,
    # since the parser uses it for the flagged.raw_row payload.
    for row, kwargs in zip(out.rows, rows):
        row.model_dump = MagicMock(return_value=dict(kwargs))
    return out


# -----------------------------------------------------------------------------
# CSV — header variants
# -----------------------------------------------------------------------------


def test_parse_simple_csv_with_header(fixtures_dir, integration_db_session):
    mock_out = _llm_output(
        [
            {"description": "aluguel", "due_day": 10, "value": Decimal("2500")},
            {"description": "academia", "due_day": 5, "value": Decimal("120")},
        ]
    )
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert isinstance(result, SpreadsheetParseResult)
    assert len(result.rows) == 2
    assert result.flagged == []
    assert result.total_input_rows == 2
    assert result.rows[0].description == "aluguel"
    assert result.rows[0].due_day == 10
    assert result.rows[0].value == Decimal("2500")
    assert result.rows[1].description == "academia"
    assert result.rows[1].due_day == 5
    assert result.rows[1].value == Decimal("120")


def test_parse_csv_columns_in_different_order(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_reordered.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert len(result.rows) == 1
    assert result.rows[0].description == "aluguel"
    assert result.rows[0].due_day == 10
    assert result.rows[0].value == Decimal("2500")


def test_parse_csv_with_extra_columns(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_extra_columns.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert len(result.rows) == 1
    assert result.rows[0].description == "aluguel"


def test_parse_csv_no_header(fixtures_dir, integration_db_session):
    # Without header, pandas with no explicit header still places the first row
    # as columns. The LLM is the one resolving semantics; we just simulate it
    # returning two valid bills.
    mock_out = _llm_output(
        [
            {"description": "aluguel", "due_day": 10, "value": Decimal("2500")},
            {"description": "academia", "due_day": 5, "value": Decimal("120")},
        ]
    )
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "no_header.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert len(result.rows) == 2


# -----------------------------------------------------------------------------
# XLSX / ODS
# -----------------------------------------------------------------------------


def test_parse_xlsx_via_openpyxl(tmp_path, integration_db_session):
    wb = Workbook()
    ws = wb.active
    ws.append(["description", "value", "due_day"])
    ws.append(["aluguel", 2500, 10])
    p = tmp_path / "g.xlsx"
    wb.save(p)

    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(path=p, original_name="g.xlsx", session=integration_db_session)
    assert len(result.rows) == 1


def test_parse_ods_via_odf(tmp_path, integration_db_session):
    pytest.importorskip("odf")
    df = pd.DataFrame(
        [["aluguel", "2500", "10"]],
        columns=["description", "value", "due_day"],
    )
    p = tmp_path / "g.ods"
    df.to_excel(p, engine="odf", index=False)

    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(path=p, original_name="g.ods", session=integration_db_session)
    assert len(result.rows) == 1


# -----------------------------------------------------------------------------
# Local validation post-LLM
# -----------------------------------------------------------------------------


def test_parse_value_with_currency_prefix(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": "R$ 2.500,00"}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert len(result.rows) == 1
    assert result.rows[0].value == Decimal("2500.00")
    assert result.flagged == []


def test_parse_value_with_invalid_string_flags_row(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": "abc"}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert len(result.flagged) == 1
    assert result.flagged[0]["reason"] == "invalid_value"
    assert result.flagged[0]["field"] == "value"


def test_parse_invalid_due_day_flags_row(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 45, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert len(result.flagged) == 1
    assert result.flagged[0]["reason"] == "invalid_due_day"
    assert result.flagged[0]["field"] == "due_day"


def test_parse_due_day_zero_flags_row(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 0, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert result.flagged[0]["reason"] == "invalid_due_day"


def test_parse_negative_value_flags_row(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("-100")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert result.flagged[0]["reason"] == "invalid_value"


def test_parse_zero_value_flags_row(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "aluguel", "due_day": 10, "value": Decimal("0")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert result.flagged[0]["reason"] == "invalid_value"


def test_parse_empty_description_flags_row(fixtures_dir, integration_db_session):
    mock_out = _llm_output([{"description": "   ", "due_day": 10, "value": Decimal("2500")}])
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert result.flagged[0]["reason"] == "empty_description"
    assert result.flagged[0]["field"] == "description"


# -----------------------------------------------------------------------------
# Structural failures
# -----------------------------------------------------------------------------


def test_parse_empty_csv_raises(fixtures_dir):
    with pytest.raises(SpreadsheetParseError, match="empty"):
        parse_spreadsheet(
            path=fixtures_dir / "empty.csv",
            original_name="x.csv",
        )


def test_parse_header_only_csv_raises(fixtures_dir):
    with pytest.raises(SpreadsheetParseError, match="empty"):
        parse_spreadsheet(
            path=fixtures_dir / "header_only.csv",
            original_name="x.csv",
        )


def test_parse_unsupported_extension_raises(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("anything")
    with pytest.raises(SpreadsheetParseError, match="unsupported extension"):
        parse_spreadsheet(path=p, original_name="x.txt")


# -----------------------------------------------------------------------------
# LLM behavior
# -----------------------------------------------------------------------------


def test_parse_llm_returns_empty_rows(fixtures_dir, integration_db_session):
    mock_out = MagicMock()
    mock_out.rows = []
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.rows == []
    assert result.flagged == []
    assert result.total_input_rows == 2


def test_parse_llm_propagates_structured_output_error(fixtures_dir, integration_db_session):
    from pydantic import BaseModel

    class _Dummy(BaseModel):
        x: int = 0

    err = StructuredOutputError(
        "x",
        attempts=3,
        last_error=None,
        schema=_Dummy,
    )
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        side_effect=err,
    ):
        with pytest.raises(StructuredOutputError):
            parse_spreadsheet(
                path=fixtures_dir / "header_simple.csv",
                original_name="g.csv",
                session=integration_db_session,
            )


def test_parse_llm_propagates_budget_exceeded(fixtures_dir, integration_db_session):
    from datetime import date

    err = BudgetExceededError(
        current_spend=Decimal("6"),
        budget=Decimal("5"),
        month=date(2026, 4, 1),
        reset_date=date(2026, 5, 1),
    )
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        side_effect=err,
    ):
        with pytest.raises(BudgetExceededError):
            parse_spreadsheet(
                path=fixtures_dir / "header_simple.csv",
                original_name="g.csv",
                session=integration_db_session,
            )


def test_parse_total_input_rows_reflects_dataframe_length(fixtures_dir, integration_db_session):
    mock_out = _llm_output([])
    mock_out.rows = []
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    assert result.total_input_rows == 2


# -----------------------------------------------------------------------------
# Session ownership when caller does not pass session
# -----------------------------------------------------------------------------


def test_parse_session_owned_locally_when_not_passed(cli_db, fixtures_dir):
    """When session=None, parse_spreadsheet must open its own session, allow
    the LLM callback to write a llm_usage row and commit it before returning.
    Mirrors the owns_session pattern from feature 10."""
    engine, _ = cli_db

    captured = {}

    def fake_llm_parse_rows(*, sample, original_name, session):
        captured["session"] = session
        record = LLMUsageModel(
            timestamp=datetime.now(timezone.utc),
            function_role="parser_spreadsheet",
            provider=LLMProvider.openai,
            model="gpt-4o-mini",
            input_tokens=10,
            output_tokens=5,
            latency_ms=42,
            cost_estimate=Decimal("0.0001"),
        )
        session.add(record)
        session.flush()
        out = MagicMock()
        out.rows = []
        return out

    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        side_effect=fake_llm_parse_rows,
    ):
        result = parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=None,
        )

    assert result.rows == []
    assert isinstance(captured["session"], Session)

    with Session(engine) as fresh:
        count = fresh.scalar(select(func.count()).select_from(LLMUsageModel))
    assert count >= 1


# -----------------------------------------------------------------------------
# Sample truncation
# -----------------------------------------------------------------------------


def test_dataframe_to_sample_truncates_long_input():
    # 30 very long rows → max_rows isn't exceeded but max_chars is, forcing the
    # `[truncated]` cut. Each line is well over 200 chars so we definitely
    # cross the 6000 char ceiling.
    df = pd.DataFrame(
        {
            "description": ["x" * 500 for _ in range(30)],
            "value": ["1000" for _ in range(30)],
            "due_day": ["10" for _ in range(30)],
        }
    )
    sample = dataframe_to_sample(df)
    assert len(sample) <= 6000 + len("\n... [truncated]")
    assert "[truncated]" in sample


def test_dataframe_to_sample_includes_more_rows_truncated_marker():
    # 50 rows, max_rows defaults to 30 → expect "(20 more rows truncated)"
    df = pd.DataFrame(
        {
            "description": [f"row{i}" for i in range(50)],
            "value": ["1000" for _ in range(50)],
            "due_day": ["10" for _ in range(50)],
        }
    )
    sample = dataframe_to_sample(df)
    assert "20 more rows truncated" in sample


# -----------------------------------------------------------------------------
# Logs
# -----------------------------------------------------------------------------


def test_parse_logs_flagged_rows(log_sink, fixtures_dir, integration_db_session):
    mock_out = _llm_output(
        [
            {"description": "aluguel", "due_day": 10, "value": Decimal("2500")},
            {"description": "  ", "due_day": 5, "value": Decimal("120")},
        ]
    )
    with patch(
        "polaris.ingestion.parsers._spreadsheet_llm.llm_parse_rows",
        return_value=mock_out,
    ):
        parse_spreadsheet(
            path=fixtures_dir / "header_simple.csv",
            original_name="g.csv",
            session=integration_db_session,
        )
    out = log_sink.getvalue()
    assert "WARNING" in out
    assert "row flagged" in out
    assert "empty_description" in out


# -----------------------------------------------------------------------------
# Result shape
# -----------------------------------------------------------------------------


def test_parsed_fixed_expense_row_is_pydantic_v2():
    row = ParsedFixedExpenseRow(
        description="aluguel",
        due_day=10,
        value=Decimal("2500"),
    )
    assert row.description == "aluguel"
    assert row.due_day == 10
    assert row.value == Decimal("2500")
    assert row.raw_row == {}


def test_parsed_fixed_expense_row_rejects_invalid_due_day():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ParsedFixedExpenseRow(
            description="x",
            due_day=45,
            value=Decimal("100"),
        )
