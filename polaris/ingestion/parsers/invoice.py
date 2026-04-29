"""Credit-card invoice PDF parser.

Pipeline: `pdftotext` extraction → header heuristics → LLM structured parse →
local validation per line. Returns an `InvoiceParseResult` even when zero lines
are valid; only raises `InvoiceParseError` on structural failure (pdftotext
unavailable / failed).

This feature does not persist or match against existing purchases — that is
feature 23's job.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.db import engine as _engine_module
from polaris.ingestion._pdf import extract_pdf_text
from polaris.ingestion.parsers._invoice_heuristics import (
    detect_last_four_digits,
    detect_reference_month,
)
from polaris.ingestion.parsers._invoice_llm import llm_parse_invoice
from polaris.ingestion.parsers._value_coerce import (
    coerce_date,
    coerce_decimal,
    coerce_year_month,
)


class InvoiceParseError(Exception):
    """Structural failure: PDF unreadable even after pdftotext."""


class ParsedInvoiceLine(BaseModel):
    description: str
    value: Decimal
    installment_current: int
    installments_total: int
    last_installment_month: str  # YYYY-MM
    raw_description: str


class ParsedInvoiceHeader(BaseModel):
    last_four_digits: str | None = None
    reference_month: str | None = None
    closing_date: date | None = None
    due_date: date | None = None
    total_value: Decimal | None = None


class InvoiceParseResult(BaseModel):
    header: ParsedInvoiceHeader
    lines: list[ParsedInvoiceLine]
    flagged: list[dict]
    total_input_lines: int


def _line_to_dict(raw: Any) -> dict:
    """Best-effort dict view of an LLM-emitted line for diagnostics."""
    if hasattr(raw, "model_dump"):
        try:
            return raw.model_dump()
        except Exception:
            pass
    if hasattr(raw, "__dict__"):
        return {k: v for k, v in raw.__dict__.items() if not k.startswith("_")}
    return {}


def _expected_last_installment_month(ref_month: str, inst_total: int, inst_curr: int) -> str:
    """Return YYYY-MM = ref_month + (inst_total - inst_curr) months."""
    ry, rm = map(int, ref_month.split("-"))
    offset = inst_total - inst_curr
    ey = ry + (rm - 1 + offset) // 12
    em = (rm - 1 + offset) % 12 + 1
    return f"{ey:04d}-{em:02d}"


def _validate_line(raw: Any, ref_month: str | None) -> tuple[ParsedInvoiceLine | None, dict | None]:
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
    if value is None or value <= 0:
        return None, {
            "reason": "invalid_value",
            "field": "value",
            "raw_line": raw_line,
        }

    try:
        inst_total = int(getattr(raw, "installments_total"))
    except (TypeError, ValueError):
        return None, {
            "reason": "invalid_installments_total",
            "field": "installments_total",
            "raw_line": raw_line,
        }
    if inst_total < 1:
        return None, {
            "reason": "invalid_installments_total",
            "field": "installments_total",
            "raw_line": raw_line,
        }

    try:
        inst_curr = int(getattr(raw, "installment_current"))
    except (TypeError, ValueError):
        return None, {
            "reason": "invalid_installment",
            "field": "installment_current",
            "raw_line": raw_line,
        }
    if not 1 <= inst_curr <= inst_total:
        return None, {
            "reason": "invalid_installment",
            "field": "installment_current",
            "raw_line": raw_line,
        }

    last_im = coerce_year_month(getattr(raw, "last_installment_month", None))
    if last_im is None:
        return None, {
            "reason": "inconsistent_last_installment",
            "field": "last_installment_month",
            "raw_line": raw_line,
        }

    if ref_month is not None:
        expected = _expected_last_installment_month(ref_month, inst_total, inst_curr)
        if last_im != expected:
            return None, {
                "reason": "inconsistent_last_installment",
                "field": "last_installment_month",
                "raw_line": raw_line,
            }

    raw_desc = str(getattr(raw, "raw_description", "") or desc)

    return (
        ParsedInvoiceLine(
            description=desc,
            value=value,
            installment_current=inst_curr,
            installments_total=inst_total,
            last_installment_month=last_im,
            raw_description=raw_desc,
        ),
        None,
    )


def parse_invoice(
    *,
    path: Path,
    original_name: str | None,
    session: Session | None = None,
) -> InvoiceParseResult:
    """Parse a credit-card invoice PDF.

    Pipeline: `extract_pdf_text` → header heuristics → LLM parse → local
    validation. Heuristic for `last_four_digits` overrides the LLM when both
    are present and disagree (number is deterministic in PDFs; LLMs may
    hallucinate). LLM has precedence on `reference_month`; if missing, falls
    back to heuristic; if still missing, the header keeps `reference_month=None`
    (logged at WARNING; feature 23 is the disambiguator).

    Session ownership mirrors `get_llm`: `session=None` opens a local session,
    commits at the end, rolls back on error. Explicit session leaves the caller
    in control.
    """
    try:
        pdf_text, pages = extract_pdf_text(path)
    except RuntimeError as exc:
        raise InvoiceParseError(f"pdftotext failed: {exc}") from exc

    logger.info(
        "parser_invoice: extracted {} chars across {} pages from {}",
        len(pdf_text),
        pages,
        original_name,
    )

    last_four_h = detect_last_four_digits(pdf_text)
    ref_month_h = detect_reference_month(pdf_text)

    owns_session = session is None
    if owns_session:
        ctx = _engine_module.get_session()
        effective_session = ctx.__enter__()
        try:
            try:
                llm_out = llm_parse_invoice(
                    pdf_text=pdf_text,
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
        llm_out = llm_parse_invoice(pdf_text=pdf_text, original_name=original_name, session=session)

    # Header merge: heuristic wins for last_four_digits when present.
    llm_last_four = getattr(llm_out.header, "last_four_digits", None)
    if last_four_h is not None:
        last_four = last_four_h
        if llm_last_four is not None and llm_last_four != last_four_h:
            logger.warning(
                "parser_invoice: last_four mismatch heuristic={} llm={}, using heuristic",
                last_four_h,
                llm_last_four,
            )
    else:
        last_four = llm_last_four

    # Reference month: LLM precedence, fallback to heuristic.
    llm_ref_month = coerce_year_month(getattr(llm_out.header, "reference_month", None))
    reference_month = llm_ref_month or ref_month_h
    if reference_month is None:
        logger.warning(
            "parser_invoice: reference_month missing in {}",
            original_name,
        )

    header = ParsedInvoiceHeader(
        last_four_digits=last_four,
        reference_month=reference_month,
        closing_date=coerce_date(getattr(llm_out.header, "closing_date", None)),
        due_date=coerce_date(getattr(llm_out.header, "due_date", None)),
        total_value=coerce_decimal(getattr(llm_out.header, "total_value", None)),
    )

    valid: list[ParsedInvoiceLine] = []
    flagged: list[dict] = []
    for raw in llm_out.lines:
        line, flag = _validate_line(raw, reference_month)
        if line is not None:
            valid.append(line)
        else:
            assert flag is not None
            raw_desc = flag.get("raw_line", {}).get("raw_description", "")
            logger.warning(
                "parser_invoice: line flagged: reason={} field={} raw={}",
                flag["reason"],
                flag.get("field"),
                raw_desc,
            )
            flagged.append(flag)

    logger.info(
        "parser_invoice: parsed header (card={}, ref={}) and {} lines ({} flagged) from {}",
        header.last_four_digits,
        header.reference_month,
        len(valid),
        len(flagged),
        original_name,
    )

    return InvoiceParseResult(
        header=header,
        lines=valid,
        flagged=flagged,
        total_input_lines=len(llm_out.lines),
    )
