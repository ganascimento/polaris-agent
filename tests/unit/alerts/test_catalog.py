from polaris.alerts.domain.catalog import (
    ALERT_CATALOG,
    AlertCatalogEntry,
    get_catalog_entry,
)

CANONICAL_IDS: tuple[str, ...] = (
    "low_balance",
    "overdue_unpaid",
    "invoice_above_average",
    "category_over_average",
    "idle_personal_spending",
    "new_subscription",
    "subscription_overlimit",
    "installment_freed_next",
    "surplus_streak",
    "commitment_ending",
    "bills_due_today",
    "invoice_closed",
)

EXPECTED_THRESHOLDS: dict[str, dict | None] = {
    "low_balance": {"min_balance": 0},
    "overdue_unpaid": None,
    "invoice_above_average": {"pct_above_avg_3m": 20},
    "category_over_average": {"pct_of_avg_3m": 100},
    "idle_personal_spending": {"weeks": 3},
    "new_subscription": None,
    "subscription_overlimit": {"max_per_subcategory": 3},
    "installment_freed_next": None,
    "surplus_streak": {"months": 3},
    "commitment_ending": {"months_ahead": 3},
    "bills_due_today": None,
    "invoice_closed": None,
}


def test_catalog_is_tuple():
    assert isinstance(ALERT_CATALOG, tuple)


def test_catalog_has_12_entries():
    assert len(ALERT_CATALOG) == 12


def test_catalog_entries_are_alert_catalog_entry():
    for entry in ALERT_CATALOG:
        assert isinstance(entry, AlertCatalogEntry)


def test_catalog_alert_ids_are_unique():
    ids = [e.alert_id for e in ALERT_CATALOG]
    assert len(set(ids)) == len(ids) == 12


def test_catalog_contains_canonical_ids():
    ids = [e.alert_id for e in ALERT_CATALOG]
    assert set(ids) == set(CANONICAL_IDS)


def test_catalog_preserves_prd_order():
    ids = tuple(e.alert_id for e in ALERT_CATALOG)
    assert ids == CANONICAL_IDS


def test_catalog_entries_default_enabled_is_true():
    for entry in ALERT_CATALOG:
        assert entry.default_enabled is True


def test_catalog_thresholds_match_prd():
    by_id = {e.alert_id: e for e in ALERT_CATALOG}
    for alert_id, expected in EXPECTED_THRESHOLDS.items():
        assert by_id[alert_id].default_thresholds == expected, alert_id


def test_catalog_alerts_without_parameter_have_none_thresholds():
    by_id = {e.alert_id: e for e in ALERT_CATALOG}
    for alert_id in (
        "overdue_unpaid",
        "new_subscription",
        "installment_freed_next",
        "bills_due_today",
        "invoice_closed",
    ):
        assert by_id[alert_id].default_thresholds is None, alert_id


def test_catalog_entries_have_non_empty_description():
    for entry in ALERT_CATALOG:
        assert isinstance(entry.description, str) and entry.description.strip()


def test_alert_catalog_entry_is_frozen():
    entry = ALERT_CATALOG[0]
    import dataclasses

    assert dataclasses.is_dataclass(entry)
    # frozen dataclass — assignment should raise FrozenInstanceError
    try:
        entry.alert_id = "mutated"  # type: ignore[misc]
    except dataclasses.FrozenInstanceError:
        return
    raise AssertionError("AlertCatalogEntry must be a frozen dataclass")


def test_get_catalog_entry_known_returns_entry():
    entry = get_catalog_entry("low_balance")
    assert entry is not None
    assert entry.alert_id == "low_balance"
    assert entry.default_thresholds == {"min_balance": 0}


def test_get_catalog_entry_unknown_returns_none():
    assert get_catalog_entry("does_not_exist") is None
