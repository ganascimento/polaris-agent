from __future__ import annotations

from pathlib import Path

from loguru import logger

_DEFAULT_SAMPLE_LIMIT = 2000


def _read_xlsx_sample(path: Path, limit: int) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError:
        logger.warning("openpyxl not available; xlsx sample empty")
        return ""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        lines: list[str] = []
        chars = 0
        for row in ws.iter_rows(values_only=True):
            cells = [str(c) if c is not None else "" for c in row]
            line = ",".join(cells)
            lines.append(line)
            chars += len(line) + 1
            if chars >= limit:
                break
    finally:
        wb.close()
    return "\n".join(lines)[:limit]


def _read_ods_sample(path: Path, limit: int) -> str:
    try:
        from odf import table, text
        from odf.opendocument import load
    except ImportError:
        logger.warning("odfpy not available; ods sample empty")
        return ""
    doc = load(str(path))
    out_lines: list[str] = []
    chars = 0
    for row in doc.spreadsheet.getElementsByType(table.TableRow):
        cells = []
        for cell in row.getElementsByType(table.TableCell):
            paragraphs = cell.getElementsByType(text.P)
            content = "".join(str(p) for p in paragraphs)
            cells.append(content)
        line = ",".join(cells)
        out_lines.append(line)
        chars += len(line) + 1
        if chars >= limit:
            break
    return "\n".join(out_lines)[:limit]


def read_sample(
    path: Path,
    *,
    mime_type: str | None,
    pdf_text: str | None,
    limit: int = _DEFAULT_SAMPLE_LIMIT,
) -> str:
    """Build a textual sample (up to `limit` chars) usable as LLM input."""
    if pdf_text is not None:
        return pdf_text[:limit]
    suffix = path.suffix.lower()
    if suffix == ".csv" or mime_type in {"text/csv", "application/csv"}:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    if suffix == ".xlsx":
        return _read_xlsx_sample(path, limit)
    if suffix == ".ods":
        return _read_ods_sample(path, limit)
    # Last resort: try to read bytes and decode best-effort.
    try:
        return path.read_bytes()[:limit].decode(errors="replace")
    except OSError as exc:
        logger.warning("failed to read sample for {}: {}", path, exc)
        return ""
