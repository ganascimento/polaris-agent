"""Unit tests for Pydantic schemas in polaris/tools/_schemas/alerts.py."""

import pytest
from pydantic import ValidationError

from polaris.tools._schemas.alerts import (
    DisableAlertInput,
    EnableAlertInput,
    ListAlertsInput,
    ListRecentTriggersInput,
    UpdateAlertThresholdInput,
)


def test_list_alerts_input_accepts_no_args() -> None:
    ListAlertsInput()


def test_list_alerts_input_rejects_extra_args() -> None:
    with pytest.raises(ValidationError):
        ListAlertsInput(foo="bar")


def test_enable_alert_input_requires_alert_id() -> None:
    with pytest.raises(ValidationError):
        EnableAlertInput()
    x = EnableAlertInput(alert_id="low_balance")
    assert x.alert_id == "low_balance"


def test_enable_alert_input_rejects_empty_alert_id() -> None:
    with pytest.raises(ValidationError):
        EnableAlertInput(alert_id="")


def test_disable_alert_input_requires_alert_id() -> None:
    with pytest.raises(ValidationError):
        DisableAlertInput()
    x = DisableAlertInput(alert_id="overdue_unpaid")
    assert x.alert_id == "overdue_unpaid"


def test_update_alert_threshold_input_requires_fields() -> None:
    with pytest.raises(ValidationError):
        UpdateAlertThresholdInput()
    with pytest.raises(ValidationError):
        UpdateAlertThresholdInput(alert_id="low_balance")
    with pytest.raises(ValidationError):
        UpdateAlertThresholdInput(alert_id="low_balance", key="min_balance")


def test_update_alert_threshold_input_accepts_int_value() -> None:
    x = UpdateAlertThresholdInput(alert_id="low_balance", key="min_balance", value=1000)
    assert x.value == 1000


def test_update_alert_threshold_input_accepts_float_value() -> None:
    x = UpdateAlertThresholdInput(
        alert_id="invoice_above_average", key="pct_above_avg_3m", value=15.5
    )
    assert x.value == 15.5


def test_update_alert_threshold_input_accepts_string_value() -> None:
    x = UpdateAlertThresholdInput(alert_id="low_balance", key="min_balance", value="500")
    assert x.value == "500"


def test_list_recent_triggers_input_default_limit() -> None:
    x = ListRecentTriggersInput()
    assert x.limit == 10
    assert x.alert_id is None


def test_list_recent_triggers_input_validates_limit_bounds() -> None:
    ListRecentTriggersInput(limit=1)
    ListRecentTriggersInput(limit=100)
    with pytest.raises(ValidationError):
        ListRecentTriggersInput(limit=0)
    with pytest.raises(ValidationError):
        ListRecentTriggersInput(limit=101)


def test_list_recent_triggers_input_accepts_alert_id_filter() -> None:
    x = ListRecentTriggersInput(alert_id="low_balance")
    assert x.alert_id == "low_balance"


def test_all_schemas_forbid_extra_keys() -> None:
    for cls, kwargs in (
        (EnableAlertInput, {"alert_id": "low_balance", "extra": "x"}),
        (DisableAlertInput, {"alert_id": "low_balance", "extra": "x"}),
        (
            UpdateAlertThresholdInput,
            {"alert_id": "low_balance", "key": "min_balance", "value": 1, "extra": "x"},
        ),
        (ListRecentTriggersInput, {"alert_id": "x", "limit": 5, "extra": "x"}),
    ):
        with pytest.raises(ValidationError):
            cls(**kwargs)
