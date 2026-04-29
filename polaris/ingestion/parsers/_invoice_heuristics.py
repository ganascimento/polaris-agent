"""Header heuristics for `parse_invoice`.

Two responsibilities:
- `detect_last_four_digits` runs before the LLM and is *authoritative* over the
  LLM result (number is deterministic in the PDF; LLMs occasionally hallucinate
  digits).
- `detect_reference_month` is a *fallback*: only consulted when the LLM did not
  return a `reference_month`.
"""

from __future__ import annotations

import re

from loguru import logger

_LAST_FOUR_PATTERNS = (
    re.compile(r"\b(?:final|nº)\s*(\d{4})\b", re.IGNORECASE),
    re.compile(r"\*{4,}\s*(\d{4})"),
)


def detect_last_four_digits(text: str) -> str | None:
    """Return the first 4-digit candidate found, or None.

    Matches `final 1234`, `nº 1234`, `**** 1234`. Multiple distinct candidates
    log a warning and the first match wins.
    """
    candidates: list[str] = []
    for pat in _LAST_FOUR_PATTERNS:
        candidates.extend(pat.findall(text))
    if not candidates:
        return None
    unique = list(dict.fromkeys(candidates))
    if len(unique) > 1:
        logger.warning(
            "parser_invoice: multiple last_four candidates: {}",
            unique,
        )
    return unique[0]


_REF_MONTH_PATTERNS = (
    re.compile(r"vencimento[^\d]*\d{2}/(\d{2})/(\d{4})", re.IGNORECASE),
    re.compile(r"refer[eê]ncia[^\d]*(\d{2})/(\d{4})", re.IGNORECASE),
)


def detect_reference_month(text: str) -> str | None:
    """Return `YYYY-MM` extracted from the invoice header text, or None."""
    for pat in _REF_MONTH_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        groups = m.groups()
        if len(groups) == 2:
            month, year = groups
            return f"{year}-{month}"
    return None
