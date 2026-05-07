from datetime import UTC, datetime

from polaris.infra.llm.prompt_context import today_preamble, with_today


def test_today_preamble_uses_provided_now():
    fixed = datetime(2026, 5, 6, 12, 0, tzinfo=UTC)
    out = today_preamble(now=fixed)
    assert "2026-05-06" in out
    assert "Wednesday" in out


def test_today_preamble_defaults_to_now(monkeypatch):
    out = today_preamble()
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    assert today in out


def test_with_today_prepends_preamble():
    fixed = datetime(2026, 5, 6, tzinfo=UTC)
    body = "You are an agent."
    out = with_today(body, now=fixed)
    assert out.startswith("Current date: 2026-05-06")
    assert out.endswith(body)
    assert "\n\n" in out
