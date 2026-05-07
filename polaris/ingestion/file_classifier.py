from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from polaris.infra.db import engine as _engine_module
from polaris.infra.llm import StructuredOutputError


class FileCategory(str, Enum):
    fixed_expenses_spreadsheet = "fixed_expenses_spreadsheet"
    bank_statement = "bank_statement"
    credit_card_invoice = "credit_card_invoice"
    unknown = "unknown"


class FileClassificationResult(BaseModel):
    category: FileCategory
    reason: Literal["pdf_image_rejected", "heuristic_match", "llm_decision"]
    confidence: Literal["low", "medium", "high"]


class PdfImageError(Exception):
    def __init__(self, *, chars_per_page: float, pages: int) -> None:
        super().__init__(
            f"PDF appears to be image/scan: {chars_per_page:.1f} chars/page across {pages} pages"
        )
        self.chars_per_page = chars_per_page
        self.pages = pages


class UnknownFileError(Exception):
    pass


def _classify_with_llm(
    *,
    sample_text: str,
    original_name: str | None,
    session: Session,
) -> FileClassificationResult:
    """Run the LLM branch and shape the result. Caller manages the session
    lifecycle (commit/rollback)."""
    # Local import to keep module-level imports light and avoid pulling LangChain
    # for purely heuristic paths.
    from polaris.ingestion._llm_classifier import llm_classify

    try:
        output = llm_classify(
            sample_text=sample_text,
            original_name=original_name,
            session=session,
        )
    except StructuredOutputError as exc:
        raise UnknownFileError("LLM exhausted retries while classifying file") from exc

    if output.category is FileCategory.unknown:
        raise UnknownFileError(f"LLM categorized as unknown (confidence={output.confidence})")
    return FileClassificationResult(
        category=output.category,
        reason="llm_decision",
        confidence=output.confidence,
    )


def classify_file(
    *,
    path: Path,
    mime_type: str | None,
    original_name: str | None,
    session: Session | None = None,
) -> FileClassificationResult:
    """Route an uploaded file into one of four categories.

    Pipeline: PDF-image rejection -> cheap heuristic -> LLM fallback. The LLM
    is only invoked when both prior stages fail to decide.

    When `session` is None and the LLM is required, opens its own session and
    commits at the end (mirrors the `owns_session` pattern from `get_llm`).
    """
    # Local imports keep heavy deps (openpyxl, subprocess) out of import-time of
    # callers that only need the public types.
    from polaris.ingestion._heuristics import heuristic_classify
    from polaris.ingestion._pdf import (
        PDF_IMAGE_CHARS_PER_PAGE_THRESHOLD,
        extract_pdf_text,
    )
    from polaris.ingestion._sample import read_sample

    is_pdf = path.suffix.lower() == ".pdf" or mime_type == "application/pdf"
    pdf_text: str | None = None
    if is_pdf:
        text, pages = extract_pdf_text(path)
        chars = len(text.strip())
        cpp = chars / max(1, pages) if pages > 0 else 0.0
        if pages <= 0 or cpp < PDF_IMAGE_CHARS_PER_PAGE_THRESHOLD:
            logger.warning(
                "file classifier: PDF image rejected ({:.1f} chars/page across {} pages) for {}",
                cpp,
                pages,
                original_name,
            )
            raise PdfImageError(chars_per_page=cpp, pages=pages)
        pdf_text = text

    category = heuristic_classify(
        path=path,
        mime_type=mime_type,
        original_name=original_name,
        pdf_text=pdf_text,
    )
    if category is not None:
        logger.info(
            "file classifier: heuristic decided {} for {}",
            category.value,
            original_name,
        )
        return FileClassificationResult(
            category=category, reason="heuristic_match", confidence="high"
        )

    sample = read_sample(path, mime_type=mime_type, pdf_text=pdf_text)

    owns_session = session is None
    if owns_session:
        ctx = _engine_module.get_session()
        effective_session = ctx.__enter__()
        try:
            try:
                result = _classify_with_llm(
                    sample_text=sample,
                    original_name=original_name,
                    session=effective_session,
                )
            except Exception:
                effective_session.rollback()
                raise
            else:
                effective_session.commit()
                return result
        finally:
            ctx.__exit__(None, None, None)
    else:
        return _classify_with_llm(sample_text=sample, original_name=original_name, session=session)
