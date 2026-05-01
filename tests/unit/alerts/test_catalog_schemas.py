"""Unit tests for the threshold-schema and category metadata that feature 37
adds to AlertCatalogEntry."""

from typing import get_args

import pytest
from pydantic import BaseModel, ValidationError

from polaris.alerts.domain.catalog import (
    ALERT_CATALOG,
    AlertCatalogEntry,
    AlertCategory,
    get_catalog_entry,
)

_VALID_CATEGORIES: set[str] = set(get_args(AlertCategory))


def test_alert_category_literal_has_expected_values() -> None:
    assert _VALID_CATEGORIES == {
        "cashflow",
        "spending",
        "subscription",
        "recurring",
        "summary",
    }


def test_every_entry_has_category_in_literal() -> None:
    for entry in ALERT_CATALOG:
        assert entry.category in _VALID_CATEGORIES, entry.alert_id


def test_every_entry_has_thresholds_schema_field() -> None:
    for entry in ALERT_CATALOG:
        assert hasattr(entry, "thresholds_schema")
        assert entry.thresholds_schema is None or (
            isinstance(entry.thresholds_schema, type)
            and issubclass(entry.thresholds_schema, BaseModel)
        )


def test_alerts_without_thresholds_have_none_schema() -> None:
    by_id = {e.alert_id: e for e in ALERT_CATALOG}
    for alert_id in (
        "overdue_unpaid",
        "new_subscription",
        "installment_freed_next",
        "bills_due_today",
        "invoice_closed",
    ):
        assert by_id[alert_id].thresholds_schema is None, alert_id


def test_alerts_with_thresholds_have_pydantic_schema() -> None:
    by_id = {e.alert_id: e for e in ALERT_CATALOG}
    for alert_id in (
        "low_balance",
        "invoice_above_average",
        "category_over_average",
        "idle_personal_spending",
        "subscription_overlimit",
        "surplus_streak",
        "commitment_ending",
    ):
        spec = by_id[alert_id]
        assert spec.thresholds_schema is not None, alert_id
        assert issubclass(spec.thresholds_schema, BaseModel), alert_id


def test_default_thresholds_validate_against_schema() -> None:
    for entry in ALERT_CATALOG:
        if entry.thresholds_schema is None:
            continue
        # Defaults must validate.
        entry.thresholds_schema(**(entry.default_thresholds or {}))


def test_threshold_schema_rejects_unknown_keys() -> None:
    spec = get_catalog_entry("low_balance")
    assert spec is not None and spec.thresholds_schema is not None
    with pytest.raises(ValidationError):
        spec.thresholds_schema(min_balance=0, foo="bar")


def test_threshold_schema_rejects_bad_type() -> None:
    spec = get_catalog_entry("idle_personal_spending")
    assert spec is not None and spec.thresholds_schema is not None
    with pytest.raises(ValidationError):
        spec.thresholds_schema(weeks="not-a-number")


def test_alert_catalog_entry_dataclass_has_new_fields() -> None:
    import dataclasses

    field_names = {f.name for f in dataclasses.fields(AlertCatalogEntry)}
    assert {"alert_id", "default_enabled", "default_thresholds", "description"} <= field_names
    assert {"category", "thresholds_schema"} <= field_names
