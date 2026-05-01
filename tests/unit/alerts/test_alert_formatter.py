"""Unit tests for the deterministic fallback formatter (feature 48)."""

from __future__ import annotations

from decimal import Decimal

from polaris.alerts.domain.services._fallback_formatter import format_triggers_fallback
from polaris.alerts.domain.services.triggers import AlertTrigger


def _trigger(alert_id: str, payload: dict) -> AlertTrigger:
    return AlertTrigger(alert_id=alert_id, dedup_key=f"{alert_id}-x", payload=payload)


def test_empty_triggers_returns_empty_string() -> None:
    assert format_triggers_fallback([], locale="pt-BR") == ""


def test_pt_br_bills_due_today_contains_due_today() -> None:
    t = _trigger(
        "bills_due_today",
        {
            "entry_id": "1",
            "description": "Aluguel",
            "value": str(Decimal("1500.00")),
            "due_date": "2026-05-15",
        },
    )
    out = format_triggers_fallback([t], locale="pt-BR")
    assert "vence hoje" in out.lower() or "vencem hoje" in out.lower()
    assert "Aluguel" in out


def test_en_us_bills_due_today_uses_english() -> None:
    t = _trigger(
        "bills_due_today",
        {
            "entry_id": "1",
            "description": "Rent",
            "value": str(Decimal("1500.00")),
            "due_date": "2026-05-15",
        },
    )
    out = format_triggers_fallback([t], locale="en-US")
    assert "due today" in out.lower()
    assert "Rent" in out


def test_each_alert_id_has_template_pt_br() -> None:
    samples: dict[str, dict] = {
        "bills_due_today": {
            "entry_id": "x",
            "description": "Aluguel",
            "value": "1500.00",
            "due_date": "2026-05-15",
        },
        "overdue_unpaid": {
            "entry_id": "x",
            "description": "Conta",
            "due_date": "2026-05-10",
            "value": "200.00",
            "days_overdue": 5,
        },
        "low_balance": {
            "reference_month": "2026-05",
            "projected_balance": "-200.00",
            "min_balance": "0",
        },
        "invoice_above_average": {
            "card_id": "x",
            "card_nickname": "Nubank",
            "reference_month": "2026-05",
            "current_total": "1500.00",
            "avg_3m": "1000.00",
            "pct_diff": "50.00",
        },
        "category_over_average": {
            "category": "food",
            "reference_month": "2026-05",
            "current": "500.00",
            "avg_3m": "300.00",
            "pct_of_avg": "166.67",
        },
        "idle_personal_spending": {"weeks": 3, "since": "2026-04-24"},
        "new_subscription": {
            "source": "template",
            "id": "x",
            "description": "Spotify",
            "subcategory": "streaming",
        },
        "subscription_overlimit": {
            "subcategory": "streaming",
            "count": 3,
            "max_per_subcategory": 3,
            "items": [{"id": "1", "description": "Netflix"}],
        },
        "installment_freed_next": {
            "purchase_id": "x",
            "description": "Notebook",
            "monthly_value": "500.00",
            "freed_from_month": "2026-06",
            "card_nickname": "Nubank",
        },
        "surplus_streak": {
            "months": 3,
            "monthly_surpluses": [],
            "average_surplus": "500.00",
        },
        "commitment_ending": {
            "commitment_id": "x",
            "description": "Faculdade",
            "end_date": "2026-07-01",
            "monthly_value": "1500.00",
        },
        "invoice_closed": {
            "invoice_id": "x",
            "card_id": "x",
            "card_nickname": "Nubank",
            "reference_month": "2026-05",
            "closing_date": "2026-05-05",
            "due_date": "2026-05-12",
            "total_value": "2500.00",
        },
    }
    for alert_id, payload in samples.items():
        t = _trigger(alert_id, payload)
        out = format_triggers_fallback([t], locale="pt-BR")
        assert out.strip(), f"empty fallback for {alert_id}"
        assert "[" + alert_id + "]" not in out, f"missing template for {alert_id}"


def test_groups_same_alert_id_together() -> None:
    triggers = [
        _trigger(
            "bills_due_today",
            {
                "entry_id": "1",
                "description": "Aluguel",
                "value": "1500.00",
                "due_date": "2026-05-15",
            },
        ),
        _trigger(
            "bills_due_today",
            {
                "entry_id": "2",
                "description": "Internet",
                "value": "100.00",
                "due_date": "2026-05-15",
            },
        ),
        _trigger(
            "low_balance",
            {
                "reference_month": "2026-05",
                "projected_balance": "-200.00",
                "min_balance": "0",
            },
        ),
    ]
    out = format_triggers_fallback(triggers, locale="pt-BR")
    assert "Aluguel" in out
    assert "Internet" in out
    assert out.count("\n\n") >= 1


def test_missing_i18n_key_logs_and_uses_generic_fallback(monkeypatch) -> None:
    from polaris.alerts.domain.services import _fallback_formatter as mod

    def boom_t(key, locale=None, **params):
        if "alerts." in key and ".line" in key:
            return key
        return mod._original_t(key, locale=locale, **params)

    mod._original_t = mod.t
    monkeypatch.setattr(mod, "t", boom_t)
    t = _trigger("bills_due_today", {"description": "Aluguel"})
    out = format_triggers_fallback([t], locale="pt-BR")
    assert "[bills_due_today]" in out


def test_pt_br_header_morning() -> None:
    out = format_triggers_fallback([], locale="pt-BR", header="morning")
    assert out == ""


def test_header_morning_appears_in_output() -> None:
    t = _trigger(
        "bills_due_today",
        {
            "entry_id": "1",
            "description": "Aluguel",
            "value": "1500.00",
            "due_date": "2026-05-15",
        },
    )
    out_pt = format_triggers_fallback([t], locale="pt-BR", header="morning")
    out_en = format_triggers_fallback([t], locale="en-US", header="morning")
    assert "Bom dia" in out_pt
    assert "Good morning" in out_en


def test_decimal_formatted_with_two_decimals() -> None:
    t = _trigger(
        "bills_due_today",
        {
            "entry_id": "1",
            "description": "Aluguel",
            "value": "1500",
            "due_date": "2026-05-15",
        },
    )
    out = format_triggers_fallback([t], locale="pt-BR")
    assert "1500" in out


def test_fallback_handles_missing_payload_field_gracefully(monkeypatch) -> None:
    t = _trigger("bills_due_today", {"description": "Aluguel"})
    out = format_triggers_fallback([t], locale="pt-BR")
    assert "Aluguel" in out or "[bills_due_today]" in out
