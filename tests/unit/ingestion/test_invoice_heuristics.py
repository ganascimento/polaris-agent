import io

from loguru import logger

from polaris.ingestion.parsers._invoice_heuristics import (
    detect_last_four_digits,
    detect_reference_month,
)


def test_last_four_via_final():
    assert detect_last_four_digits("FATURA Nubank final 1234") == "1234"


def test_last_four_via_final_uppercase():
    assert detect_last_four_digits("FATURA Nubank FINAL 1234") == "1234"


def test_last_four_via_n_symbol():
    assert detect_last_four_digits("Cartão nº 5678 fatura") == "5678"


def test_last_four_via_asterisks():
    assert detect_last_four_digits("**** 5678") == "5678"


def test_last_four_via_many_asterisks():
    assert detect_last_four_digits("************ 9012") == "9012"


def test_last_four_no_match():
    assert detect_last_four_digits("nada aqui") is None


def test_last_four_empty_text():
    assert detect_last_four_digits("") is None


def test_last_four_multiple_candidates_returns_first_logs_warning():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        result = detect_last_four_digits("final 1234 e **** 5678")
    finally:
        logger.remove(sink_id)
    assert result == "1234"
    out = buf.getvalue()
    assert "WARNING" in out
    assert "multiple last_four candidates" in out


def test_last_four_duplicate_match_no_warning():
    """Same digits matched twice should not log a warning."""
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        result = detect_last_four_digits("final 1234 e **** 1234")
    finally:
        logger.remove(sink_id)
    assert result == "1234"
    assert "multiple last_four candidates" not in buf.getvalue()


def test_reference_month_via_vencimento():
    assert detect_reference_month("Vencimento: 15/05/2026") == "2026-05"


def test_reference_month_via_vencimento_uppercase():
    assert detect_reference_month("VENCIMENTO 15/05/2026") == "2026-05"


def test_reference_month_via_referencia():
    assert detect_reference_month("Referência 05/2026") == "2026-05"


def test_reference_month_via_referencia_no_accent():
    assert detect_reference_month("Referencia 05/2026") == "2026-05"


def test_reference_month_no_match():
    assert detect_reference_month("nada") is None


def test_reference_month_empty_text():
    assert detect_reference_month("") is None
