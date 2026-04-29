import re

_INSTALLMENT_RE = re.compile(r"\s*\d+\s*/\s*\d+\s*")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_description(raw: str | None) -> str:
    if not raw:
        return ""
    text = raw.lower().strip()
    text = _INSTALLMENT_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text
