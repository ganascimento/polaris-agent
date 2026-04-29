import io

import pytest
from loguru import logger

from polaris.ingestion.parsers._statement_heuristics import detect_bank_name


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Extrato Nubank — abr/2026", "Nubank"),
        ("ITAÚ Personnalité", "Itaú"),
        ("Itau Uniclass", "Itaú"),
        ("Banco Bradesco S.A.", "Bradesco"),
        ("Santander Via Internet", "Santander"),
        ("Caixa Econômica Federal", "Caixa"),
        ("Caixa Economica Federal", "Caixa"),
        ("CEF agência 0001", "Caixa"),
        ("Banco do Brasil", "Banco do Brasil"),
        ("BB S.A. agência", "Banco do Brasil"),
        ("Banco genérico XYZ", None),
        ("", None),
    ],
)
def test_detect_bank_name(text, expected):
    assert detect_bank_name(text) == expected


def test_detect_bank_name_multiple_candidates_logs_warning():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        result = detect_bank_name("Itaú vs. Bradesco")
    finally:
        logger.remove(sink_id)
    assert result in {"Itaú", "Bradesco"}
    out = buf.getvalue()
    assert "WARNING" in out
    assert "multiple bank candidates" in out


def test_detect_bank_name_first_match_wins_when_multiple():
    """Order in `_BANK_PATTERNS` determines precedence: Nubank checked before Itaú."""
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        result = detect_bank_name("Extrato Nubank Itaú parceiro")
    finally:
        logger.remove(sink_id)
    assert result == "Nubank"
    assert "WARNING" in buf.getvalue()


def test_detect_bank_name_word_boundary_avoids_false_positive():
    """`bb` is part of `BB` only with whitespace/period — `bbq` should not match."""
    assert detect_bank_name("ribbon bbq joint") is None
