from datetime import UTC, datetime

import pytest

from polaris.alerts.domain.alert_config import AlertConfig
from polaris.alerts.domain.exceptions import UnknownAlertError


def test_alert_config_post_init_accepts_valid_id():
    cfg = AlertConfig(
        alert_id="low_balance",
        enabled=True,
        thresholds={"min_balance": 0},
        updated_at=datetime.now(UTC),
    )
    assert cfg.alert_id == "low_balance"
    assert cfg.enabled is True


def test_alert_config_post_init_rejects_unknown_id():
    with pytest.raises(UnknownAlertError):
        AlertConfig(
            alert_id="ghost_alert",
            enabled=True,
            thresholds=None,
            updated_at=datetime.now(UTC),
        )


def test_alert_config_accepts_none_thresholds():
    cfg = AlertConfig(
        alert_id="overdue_unpaid",
        enabled=True,
        thresholds=None,
        updated_at=datetime.now(UTC),
    )
    assert cfg.thresholds is None


def test_unknown_alert_error_carries_alert_id():
    try:
        AlertConfig(
            alert_id="ghost",
            enabled=True,
            thresholds=None,
            updated_at=datetime.now(UTC),
        )
    except UnknownAlertError as exc:
        assert exc.alert_id == "ghost"
        return
    raise AssertionError("expected UnknownAlertError")
