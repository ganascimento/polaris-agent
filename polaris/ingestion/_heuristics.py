from __future__ import annotations

import csv
import re
from pathlib import Path

from loguru import logger

from polaris.ingestion.file_classifier import FileCategory

_FIXED_EXPENSE_TERMS: frozenset[str] = frozenset(
    {
        "descrição",
        "descricao",
        "description",
        "gasto",
        "value",
        "vencimento",
        "due",
        "due_day",
        "dia",
    }
)

# `valor` is intentionally excluded from both sets — it is too generic and
# overlaps fixed-expense vs bank-statement spreadsheets. Distinctive sibling
# terms (vencimento/dia vs saldo/data) carry the discrimination signal.
_BANK_TERMS: frozenset[str] = frozenset(
    {
        "data",
        "date",
        "histórico",
        "historico",
        "history",
        "saldo",
        "balance",
        "débito",
        "debito",
        "crédito",
        "credito",
    }
)

_INVOICE_KEYWORD = re.compile(r"\b(fatura|invoice|cartão|cartao|credit card)\b", re.IGNORECASE)
_INVOICE_INSTALLMENT = re.compile(r"\d+/\d+")
_STATEMENT_KEYWORD = re.compile(r"\b(extrato|statement|saldo|balance)\b", re.IGNORECASE)

_MIN_HEADER_MATCHES = 2


def _normalize(token: str) -> str:
    return token.strip().lower()


def _classify_by_terms(headers: list[str]) -> FileCategory | None:
    tokens = {_normalize(h) for h in headers if h}
    fixed_hits = len(tokens & _FIXED_EXPENSE_TERMS)
    bank_hits = len(tokens & _BANK_TERMS)
    if fixed_hits >= _MIN_HEADER_MATCHES and fixed_hits > bank_hits:
        return FileCategory.fixed_expenses_spreadsheet
    if bank_hits >= _MIN_HEADER_MATCHES and bank_hits > fixed_hits:
        return FileCategory.bank_statement
    return None


def _extract_csv_header(path: Path) -> list[str]:
    sample = path.read_text(encoding="utf-8", errors="replace")
    if not sample.strip():
        return []
    try:
        dialect = csv.Sniffer().sniff(sample[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";"
    reader = csv.reader(sample.splitlines(), dialect=dialect)
    for row in reader:
        if any(cell.strip() for cell in row):
            return [cell for cell in row]
    return []


def _extract_xlsx_header(path: Path) -> list[str]:
    try:
        from openpyxl import load_workbook
    except ImportError:
        logger.warning("openpyxl not available; skipping xlsx heuristic")
        return []
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        for row in ws.iter_rows(values_only=True):
            cells = [str(c) for c in row if c is not None and str(c).strip()]
            if cells:
                return cells
    finally:
        wb.close()
    return []


def _extract_ods_header(path: Path) -> list[str]:
    try:
        from odf import table, text
        from odf.opendocument import load
    except ImportError:
        logger.warning("odfpy not available; skipping ods heuristic")
        return []
    doc = load(str(path))
    rows = doc.spreadsheet.getElementsByType(table.TableRow)
    for row in rows:
        cells = []
        for cell in row.getElementsByType(table.TableCell):
            paragraphs = cell.getElementsByType(text.P)
            content = "".join(str(p) for p in paragraphs).strip()
            if content:
                cells.append(content)
        if cells:
            return cells
    return []


def _classify_pdf_text(pdf_text: str) -> FileCategory | None:
    if _INVOICE_KEYWORD.search(pdf_text) and _INVOICE_INSTALLMENT.search(pdf_text):
        return FileCategory.credit_card_invoice
    if _STATEMENT_KEYWORD.search(pdf_text):
        return FileCategory.bank_statement
    return None


def heuristic_classify(
    *,
    path: Path,
    mime_type: str | None,
    original_name: str | None,
    pdf_text: str | None = None,
) -> FileCategory | None:
    """Cheap classification by extension + header tokens / PDF regex.

    Returns `None` when no rule matches with sufficient confidence; the caller
    falls back to LLM in that case.
    """
    suffix = path.suffix.lower()
    if pdf_text is not None or suffix == ".pdf" or mime_type == "application/pdf":
        if pdf_text is None:
            return None
        return _classify_pdf_text(pdf_text)

    if suffix == ".csv" or mime_type in {"text/csv", "application/csv"}:
        headers = _extract_csv_header(path)
        return _classify_by_terms(headers)
    if suffix == ".xlsx" or mime_type in {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    }:
        headers = _extract_xlsx_header(path)
        return _classify_by_terms(headers)
    if suffix == ".ods" or mime_type == "application/vnd.oasis.opendocument.spreadsheet":
        headers = _extract_ods_header(path)
        return _classify_by_terms(headers)
    return None
