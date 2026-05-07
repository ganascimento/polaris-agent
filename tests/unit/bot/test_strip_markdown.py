"""Telegram's `reply_text` (no `parse_mode`) renders markdown literally, so
LLM responses with `**bold**` show the asterisks. We sanitize before send."""

from polaris.entrypoints.bot.handlers._format import strip_markdown


def test_removes_double_asterisk_bold():
    assert strip_markdown("Pague **R$ 100,00** hoje") == "Pague R$ 100,00 hoje"


def test_removes_double_underscore_bold():
    assert strip_markdown("__Total__ devido") == "Total devido"


def test_removes_single_asterisk_italic():
    assert strip_markdown("isto é *importante*") == "isto é importante"


def test_removes_inline_code():
    assert strip_markdown("call `mark_expense_paid` now") == "call mark_expense_paid now"


def test_removes_fenced_code_block():
    assert strip_markdown("```\nfoo\nbar\n```") == "\nfoo\nbar\n"


def test_removes_fenced_code_block_with_language():
    assert strip_markdown("```python\nfoo()\n```") == "foo()\n"


def test_removes_atx_headers():
    assert strip_markdown("# Title\n## Subtitle\nbody") == "Title\nSubtitle\nbody"


def test_link_keeps_text_and_url():
    assert strip_markdown("see [docs](https://example.com)") == "see docs (https://example.com)"


def test_keeps_table_and_bullet_pipes():
    text = "| Col | Val |\n| --- | --- |\n| a   | 1   |"
    assert strip_markdown(text) == text


def test_keeps_isolated_asterisks_used_as_bullets():
    # A leading `* ` is a bullet — leave it alone (italic regex requires
    # non-word boundary on both sides plus closing `*` on same line).
    assert strip_markdown("* item one\n* item two") == "* item one\n* item two"


def test_handles_empty_string():
    assert strip_markdown("") == ""


def test_real_world_llm_response():
    """Regression: actual orchestrator output that motivated this util."""
    src = (
        "Você ainda não pagou nada do **Serviço Ronaldo**.\n"
        "**Data de Vencimento:** 31/05/2026\n"
        "**Valor:** R$ 4.000,00"
    )
    expected = (
        "Você ainda não pagou nada do Serviço Ronaldo.\n"
        "Data de Vencimento: 31/05/2026\n"
        "Valor: R$ 4.000,00"
    )
    assert strip_markdown(src) == expected
