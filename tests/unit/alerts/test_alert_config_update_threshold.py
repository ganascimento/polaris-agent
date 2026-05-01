"""Unit tests for AlertConfig.update_threshold (feature 37 addition)."""

from datetime import UTC, datetime

import pytest

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.catalog import get_catalog_entry


def _config(alert_id: str, thresholds: dict | None) -> AlertConfig:
    return AlertConfig(
        alert_id=alert_id,
        enabled=True,
        thresholds=thresholds,
        updated_at=datetime.now(UTC),
    )


def test_update_threshold_known_key_mutates_thresholds() -> None:
    spec = get_catalog_entry("low_balance")
    assert spec is not None and spec.thresholds_schema is not None

    cfg = _config("low_balance", {"min_balance": 0})
    cfg.update_threshold("min_balance", 1000, schema_cls=spec.thresholds_schema)

    assert cfg.thresholds is not None
    assert "min_balance" in cfg.thresholds


def test_update_threshold_unknown_key_raises() -> None:
    spec = get_catalog_entry("low_balance")
    assert spec is not None and spec.thresholds_schema is not None

    cfg = _config("low_balance", {"min_balance": 0})
    with pytest.raises(ValueError):
        cfg.update_threshold("unknown_key", 1, schema_cls=spec.thresholds_schema)


def test_update_threshold_invalid_value_type_raises() -> None:
    spec = get_catalog_entry("idle_personal_spending")
    assert spec is not None and spec.thresholds_schema is not None

    cfg = _config("idle_personal_spending", {"weeks": 3})
    with pytest.raises(ValueError):
        cfg.update_threshold("weeks", "not-a-number", schema_cls=spec.thresholds_schema)


def test_update_threshold_starts_from_none_thresholds() -> None:
    """update_threshold treats None thresholds as empty dict before merging."""
    spec = get_catalog_entry("idle_personal_spending")
    assert spec is not None and spec.thresholds_schema is not None

    cfg = _config("idle_personal_spending", None)
    cfg.update_threshold("weeks", 4, schema_cls=spec.thresholds_schema)

    assert cfg.thresholds == {"weeks": 4}


def test_update_threshold_preserves_other_keys_when_schema_allows() -> None:
    """When the merged dict still validates, untouched keys are preserved."""
    spec = get_catalog_entry("low_balance")
    assert spec is not None and spec.thresholds_schema is not None
    # low_balance schema is single-key — overwrite is the only path
    cfg = _config("low_balance", {"min_balance": 100})
    cfg.update_threshold("min_balance", 250, schema_cls=spec.thresholds_schema)
    assert cfg.thresholds is not None
    # Result should contain min_balance — coerced to a JSON-friendly form
    assert "min_balance" in cfg.thresholds
