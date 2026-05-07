import re

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\d{8,12}:[A-Za-z0-9_-]{30,}"), "***REDACTED-TELEGRAM-TOKEN***"),
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), "***REDACTED-ANTHROPIC-KEY***"),
    (re.compile(r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}"), "***REDACTED-OPENAI-KEY***"),
    (re.compile(r"AIza[0-9A-Za-z_-]{30,}"), "***REDACTED-GEMINI-KEY***"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{20,}"), "Bearer ***REDACTED-BEARER***"),
    (re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"), "***REDACTED-CPF***"),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "***REDACTED-EMAIL***",
    ),
    # Match phones only when an explicit separator marks them as such — bare
    # digit runs (telegram_user_id, transaction ids, timestamps) must NOT be
    # caught, otherwise the [BOOTSTRAP] log redacts the very id the user needs.
    (
        re.compile(
            r"\+?55[\s-]\(?\d{2}\)?[\s-]?9?\d{4}[\s-]\d{4}"
            r"|\(\d{2}\)\s?9?\d{4}[\s-]?\d{4}"
            r"|\b9?\d{4}[\s-]\d{4}\b"
        ),
        "***REDACTED-PHONE***",
    ),
]


def apply_patterns(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(text: str | None) -> str | None:
    if text is None or text == "":
        return text
    return apply_patterns(text)
