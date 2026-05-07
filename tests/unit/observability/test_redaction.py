import pytest

from polaris.infra.observability.redaction import redact

_LITERAL_SECRETS = {
    "telegram": "12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF",
    "openai": "sk-proj-abc123def456ghi789jkl012mno345",
    "anthropic": "sk-ant-api03-aBcDeFgHiJkLmNoPqRsTuVwXyZ",
    "gemini": "AIzaSyB-abc123_def456-ghi789jkl012mno345pq",
    "bearer": "abc123def456ghi789jkl012mno345pqr",
    "cpf_formatted": "123.456.789-00",
    "email": "contato@exemplo.com.br",
    "phone_full": "91234-5678",
    "phone_fixed": "3456-7890",
}


@pytest.mark.parametrize(
    "pattern_name,sample_input,expected_marker",
    [
        (
            "telegram",
            "token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF",
            "***REDACTED-TELEGRAM-TOKEN***",
        ),
        (
            "openai",
            "key=sk-proj-abc123def456ghi789jkl012mno345",
            "***REDACTED-OPENAI-KEY***",
        ),
        (
            "anthropic",
            "x-api-key: sk-ant-api03-aBcDeFgHiJkLmNoPqRsTuVwXyZ",
            "***REDACTED-ANTHROPIC-KEY***",
        ),
        (
            "gemini",
            "key=AIzaSyB-abc123_def456-ghi789jkl012mno345pq",
            "***REDACTED-GEMINI-KEY***",
        ),
        (
            "bearer",
            "Authorization: Bearer abc123def456ghi789jkl012mno345pqr",
            "***REDACTED-BEARER***",
        ),
        ("cpf_formatted", "doc 123.456.789-00 emitido", "***REDACTED-CPF***"),
        ("email", "fala com contato@exemplo.com.br por favor", "***REDACTED-EMAIL***"),
        ("phone_full", "Liga +55 (11) 91234-5678", "***REDACTED-PHONE***"),
        ("phone_fixed", "Liga (11) 3456-7890", "***REDACTED-PHONE***"),
    ],
)
def test_redacts_pattern(pattern_name, sample_input, expected_marker):
    redacted = redact(sample_input)
    assert expected_marker in redacted
    assert _LITERAL_SECRETS[pattern_name] not in redacted


def test_bare_digit_runs_are_not_treated_as_phones():
    # telegram_user_id, transaction ids and timestamps are bare digit runs;
    # they must survive redaction, otherwise the [BOOTSTRAP] log loses the
    # very id the operator needs to copy into AUTHORIZED_TELEGRAM_IDS.
    cases = [
        "telegram_user_id=1134567890",
        "telegram_user_id=987654321",
        "telegram_user_id=5511968123456",
        "txn_id=20240115123045",
    ]
    for sample in cases:
        assert "REDACTED-PHONE" not in redact(sample), sample


def test_redact_none_returns_none():
    assert redact(None) is None


def test_redact_empty_returns_empty():
    assert redact("") == ""


def test_redact_idempotent():
    sample = "token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF"
    once = redact(sample)
    twice = redact(once)
    assert once == twice


def test_redact_preserves_safe_content():
    sample = "this is a perfectly safe message"
    assert redact(sample) == sample


def test_redact_handles_multiple_secrets():
    sample = (
        "token=12345678:ABCDEFGHIJabcdefghijABCDEFGHIJABCDEF "
        "key=sk-ant-api03-aBcDeFgHiJkLmNoPqRsTuVwXyZ"
    )
    redacted = redact(sample)
    assert "***REDACTED-TELEGRAM-TOKEN***" in redacted
    assert "***REDACTED-ANTHROPIC-KEY***" in redacted
