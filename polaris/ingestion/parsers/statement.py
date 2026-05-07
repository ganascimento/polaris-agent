"""Bank-statement parser (PDF or CSV).

Pipeline: detect kind by extension/MIME → extract content (`pdftotext` for PDFs,
`read_tabular` + `to_csv` for CSVs) → bank heuristic on the raw content → LLM
structured parse → local validation per transaction. Returns a
`StatementParseResult` even when zero transactions are valid; only raises
`StatementParseError` on structural failure (unsupported extension, pdftotext
unavailable / failed).

Out of scope here: persistence in `bank_transaction`, dedup, matching against
`fixed_expense_entry` (feature 24); category classification (feature 29);
inline confirmation in chat (feature 25).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.infra.db import engine as _engine_module
from polaris.ingestion._pdf import extract_pdf_text
from polaris.ingestion.parsers._spreadsheet_io import read_tabular
from polaris.ingestion.parsers._statement_heuristics import detect_bank_name
from polaris.ingestion.parsers._statement_llm import llm_parse_statement
from polaris.ingestion.parsers._value_coerce import coerce_datetime, coerce_decimal


class StatementParseError(Exception):
    """Structural failure: file unreadable / unsupported extension."""


class ParsedTransaction(BaseModel):
    occurred_at: datetime
    value: Decimal  # signed: positive = inflow, negative = outflow
    description: str
    raw_description: str
    external_id: str | None = None
    pending: bool = False


class StatementParseResult(BaseModel):
    bank_name: str | None
    transactions: list[ParsedTransaction]
    flagged: list[dict]
    total_input_lines: int


def _line_to_dict(raw: Any) -> dict:
    """Best-effort dict view of an LLM-emitted transaction for diagnostics."""
    if hasattr(raw, "model_dump"):
        try:
            return raw.model_dump()
        except Exception:
            pass
    if hasattr(raw, "__dict__"):
        return {k: v for k, v in raw.__dict__.items() if not k.startswith("_")}
    return {}


def _validate_transaction(
    raw: Any,
) -> tuple[ParsedTransaction | None, dict | None]:
    raw_line = _line_to_dict(raw)

    desc_raw = getattr(raw, "description", "") or ""
    desc = str(desc_raw).strip()
    if not desc:
        return None, {
            "reason": "empty_description",
            "field": "description",
            "raw_line": raw_line,
        }

    value = coerce_decimal(getattr(raw, "value", None))
    if value is None:
        return None, {
            "reason": "invalid_value",
            "field": "value",
            "raw_line": raw_line,
        }
    if value == 0:
        return None, {
            "reason": "zero_value",
            "field": "value",
            "raw_line": raw_line,
        }

    occurred = coerce_datetime(getattr(raw, "occurred_at", None))
    if occurred is None:
        return None, {
            "reason": "invalid_datetime",
            "field": "occurred_at",
            "raw_line": raw_line,
        }

    ext_raw = getattr(raw, "external_id", None)
    if ext_raw is None:
        ext_id: str | None = None
    else:
        stripped = str(ext_raw).strip()
        ext_id = stripped if stripped else None

    raw_desc = str(getattr(raw, "raw_description", "") or desc)

    return (
        ParsedTransaction(
            occurred_at=occurred,
            value=value,
            description=desc,
            raw_description=raw_desc,
            external_id=ext_id,
            pending=bool(getattr(raw, "pending", False)),
        ),
        None,
    )


def _load_content(path: Path, mime_type: str | None) -> tuple[str, Literal["pdf_text", "csv_text"]]:
    """Dispatch by extension/MIME. Returns `(text, kind)`.

    Raises `StatementParseError` for unsupported extensions and propagates
    `pdftotext` failures wrapped as `StatementParseError`.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf" or mime_type == "application/pdf":
        try:
            text, _ = extract_pdf_text(path)
        except RuntimeError as exc:
            raise StatementParseError(f"pdftotext failed: {exc}") from exc
        return text, "pdf_text"
    if suffix == ".csv" or mime_type in {"text/csv", "application/vnd.ms-excel"}:
        df = read_tabular(path)
        return df.to_csv(index=False, sep=";"), "csv_text"
    raise StatementParseError(f"unsupported extension {suffix}")


def parse_statement(
    *,
    path: Path,
    mime_type: str | None,
    original_name: str | None,
    session: Session | None = None,
) -> StatementParseResult:
    """Parse a bank statement (PDF or CSV).

    Pipeline: `_load_content` → `detect_bank_name` (heuristic) → `llm_parse_statement`
    → local validation. The LLM has precedence over the heuristic on `bank_name`
    (full-content view); the heuristic is the fallback. Missing bank does not raise
    — feature 25 is responsible for asking the user via chat.

    Session ownership mirrors `parse_invoice`/`get_llm`: `session=None` opens a
    local session, commits at the end, rolls back on error. Explicit session
    leaves the caller in control.
    """
    content, kind = _load_content(path, mime_type)

    logger.info(
        "parser_statement: extracted {} chars from {} ({})",
        len(content),
        original_name,
        kind,
    )

    bank_hint = detect_bank_name(content)

    owns_session = session is None
    if owns_session:
        ctx = _engine_module.get_session()
        effective_session = ctx.__enter__()
        try:
            try:
                llm_out = llm_parse_statement(
                    content=content,
                    content_kind=kind,
                    original_name=original_name,
                    bank_hint=bank_hint,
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
        llm_out = llm_parse_statement(
            content=content,
            content_kind=kind,
            original_name=original_name,
            bank_hint=bank_hint,
            session=session,
        )

    # Bank name resolution: LLM precedence; heuristic fallback.
    bank_final = llm_out.bank_name or bank_hint

    valid: list[ParsedTransaction] = []
    flagged: list[dict] = []
    for raw in llm_out.transactions:
        tx, flag = _validate_transaction(raw)
        if tx is not None:
            valid.append(tx)
        else:
            assert flag is not None
            raw_desc = flag.get("raw_line", {}).get("raw_description", "")
            logger.warning(
                "parser_statement: line flagged: reason={} field={} raw={}",
                flag["reason"],
                flag.get("field"),
                raw_desc,
            )
            flagged.append(flag)

    logger.info(
        "parser_statement: parsed bank={} {} transactions ({} flagged) from {}",
        bank_final,
        len(valid),
        len(flagged),
        original_name,
    )

    return StatementParseResult(
        bank_name=bank_final,
        transactions=valid,
        flagged=flagged,
        total_input_lines=len(llm_out.transactions),
    )
