"""Bank-name heuristic for `parse_statement`.

Lightweight regex-only detection. Used as a *fallback* when the LLM does not
return `bank_name`; the LLM result has precedence (it sees the whole content
and can disambiguate when the brand appears as a partner in the body).
"""

from __future__ import annotations

import re

from loguru import logger

_BANK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bnubank\b", re.IGNORECASE), "Nubank"),
    (re.compile(r"\bita[uú]\b", re.IGNORECASE), "Itaú"),
    (re.compile(r"\bbradesco\b", re.IGNORECASE), "Bradesco"),
    (re.compile(r"\bsantander\b", re.IGNORECASE), "Santander"),
    (re.compile(r"\bcaixa\s+econ[oô]mica\b|\bcef\b", re.IGNORECASE), "Caixa"),
    (
        re.compile(r"\bbanco\s+do\s+brasil\b|\bbb\s*s\.?a\.?\b", re.IGNORECASE),
        "Banco do Brasil",
    ),
]


def detect_bank_name(text: str) -> str | None:
    """Return the canonical bank name detected, or None.

    Iterates patterns in declared order; multiple distinct hits log a warning
    and the first match wins (deterministic).
    """
    if not text:
        return None
    hits: list[str] = []
    for pat, name in _BANK_PATTERNS:
        if pat.search(text):
            hits.append(name)
    if not hits:
        return None
    if len(set(hits)) > 1:
        logger.warning("parser_statement: multiple bank candidates: {}", hits)
    return hits[0]
