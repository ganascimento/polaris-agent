from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from polaris.db import engine as _engine_module
from polaris.ingestion.parsers._spreadsheet_io import (
    dataframe_to_sample,
    read_tabular,
)
from polaris.ingestion.parsers._value_coerce import coerce_decimal


class SpreadsheetParseError(Exception):
    """Structural failure: file unreadable, empty, or unsupported extension.

    Distinct from a successful parse with zero valid rows (the latter returns
    `SpreadsheetParseResult(rows=[], ...)` instead of raising).
    """


class ParsedFixedExpenseRow(BaseModel):
    description: str
    due_day: int = Field(..., ge=1, le=31)
    value: Decimal = Field(..., gt=0)
    raw_row: dict[str, str] = Field(default_factory=dict)


class SpreadsheetParseResult(BaseModel):
    rows: list[ParsedFixedExpenseRow]
    flagged: list[dict]
    total_input_rows: int


def _row_to_dict(row: Any) -> dict:
    """Best-effort dict view of an LLM-emitted row for diagnostics."""
    if hasattr(row, "model_dump"):
        try:
            return row.model_dump()
        except Exception:
            pass
    if hasattr(row, "__dict__"):
        return {k: v for k, v in row.__dict__.items() if not k.startswith("_")}
    return {}


def _validate_row(
    row: Any,
) -> tuple[ParsedFixedExpenseRow | None, dict | None]:
    """Re-apply business rules over an LLM-emitted row.

    The LLM may return a structurally valid Pydantic shape that still violates
    domain rules (due_day=45, value="abc", empty description). Local validation
    is the safety net.
    """
    raw_row = _row_to_dict(row)

    desc_raw = getattr(row, "description", "") or ""
    desc = str(desc_raw).strip()
    if not desc:
        return None, {
            "raw_row": raw_row,
            "reason": "empty_description",
            "field": "description",
        }

    try:
        dd = int(getattr(row, "due_day"))
    except (TypeError, ValueError):
        return None, {
            "raw_row": raw_row,
            "reason": "invalid_due_day",
            "field": "due_day",
        }
    if not 1 <= dd <= 31:
        return None, {
            "raw_row": raw_row,
            "reason": "invalid_due_day",
            "field": "due_day",
        }

    coerced = coerce_decimal(getattr(row, "value"))
    if coerced is None or coerced <= 0:
        return None, {
            "raw_row": raw_row,
            "reason": "invalid_value",
            "field": "value",
        }

    return (
        ParsedFixedExpenseRow(
            description=desc,
            due_day=dd,
            value=coerced,
            raw_row={k: str(v) for k, v in raw_row.items()},
        ),
        None,
    )


def parse_spreadsheet(
    *,
    path: Path,
    original_name: str | None,
    session: Session | None = None,
) -> SpreadsheetParseResult:
    """Parse a free-format spreadsheet of fixed monthly expenses.

    Pipeline: pandas read -> LLM structured parse -> local validation. Returns
    a `SpreadsheetParseResult` even when zero rows are valid; only raises
    `SpreadsheetParseError` on structural failure (empty file, unsupported
    extension).

    Session ownership mirrors the `get_llm` pattern (feature 10): `session=None`
    opens a local session and commits at the end; an explicit session is left
    untouched (caller stays in control of the transaction).
    """
    df = read_tabular(path)
    if len(df) == 0:
        raise SpreadsheetParseError(f"spreadsheet is empty: no data rows in {original_name}")
    logger.info(
        "parser_spreadsheet: read {} rows from {}",
        len(df),
        original_name,
    )
    sample = dataframe_to_sample(df)

    # Lazy import: avoids loading langchain at import time of public re-exports.
    from polaris.ingestion.parsers._spreadsheet_llm import llm_parse_rows

    owns_session = session is None
    if owns_session:
        ctx = _engine_module.get_session()
        effective_session = ctx.__enter__()
        try:
            try:
                llm_output = llm_parse_rows(
                    sample=sample,
                    original_name=original_name,
                    session=effective_session,
                )
            except Exception:
                effective_session.rollback()
                raise
            else:
                effective_session.commit()
        finally:
            ctx.__exit__(None, None, None)
    else:
        llm_output = llm_parse_rows(sample=sample, original_name=original_name, session=session)

    valid: list[ParsedFixedExpenseRow] = []
    flagged: list[dict] = []
    for raw in llm_output.rows:
        row, flag = _validate_row(raw)
        if row is not None:
            valid.append(row)
        else:
            assert flag is not None
            logger.warning(
                "parser_spreadsheet: row flagged: reason={} field={} raw={}",
                flag["reason"],
                flag.get("field"),
                flag["raw_row"],
            )
            flagged.append(flag)

    logger.info(
        "parser_spreadsheet: parsed {} valid rows, {} flagged from {}",
        len(valid),
        len(flagged),
        original_name,
    )
    return SpreadsheetParseResult(rows=valid, flagged=flagged, total_input_rows=len(df))
