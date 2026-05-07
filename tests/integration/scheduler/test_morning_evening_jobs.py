"""Tests for cron job wrappers (feature 49)."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from polaris.entrypoints.scheduler import registry, runner
from polaris.infra.config import get_settings


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()
    registry._reset_for_tests()
    runner._reset_for_tests()
    yield
    runner._reset_for_tests()
    registry._reset_for_tests()
    get_settings.cache_clear()


def _force_register_jobs() -> None:
    import importlib

    from polaris.entrypoints.scheduler import jobs as jobs_pkg

    importlib.reload(jobs_pkg.morning_alerts)
    importlib.reload(jobs_pkg.evening_alerts)
    importlib.reload(jobs_pkg.monthly_materialization)


def test_jobs_registered() -> None:
    _force_register_jobs()
    crons = {f"{fn.__module__}.{fn.__name__}": cron for cron, fn in registry._REGISTERED_JOBS}
    assert any(
        c == "0 8 * * *" and jid.endswith("morning_alerts.run_morning_alerts")
        for jid, c in crons.items()
    )
    assert any(
        c == "0 20 * * *" and jid.endswith("evening_alerts.run_evening_alerts")
        for jid, c in crons.items()
    )
    assert any(
        c == "0 1 1 * *" and jid.endswith("monthly_materialization.run_monthly_materialization")
        for jid, c in crons.items()
    )


def test_morning_runs_dispatcher(monkeypatch) -> None:
    _force_register_jobs()
    captured = {}
    real_dispatcher = MagicMock()
    real_dispatcher.run = MagicMock(side_effect=lambda **kw: captured.update(kw) or _Result())

    class _Result:
        triggers: list = []
        sent: bool = False

    def fake_ctor(session, **kw):
        return real_dispatcher

    monkeypatch.setattr(
        "polaris.entrypoints.scheduler.jobs.morning_alerts.AlertDispatcher", fake_ctor
    )
    from polaris.entrypoints.scheduler.jobs.morning_alerts import run_morning_alerts

    run_morning_alerts()
    assert captured.get("header") == "morning"


def test_evening_runs_dispatcher(monkeypatch) -> None:
    _force_register_jobs()
    captured = {}

    class _Result:
        triggers: list = []
        sent: bool = False

    real_dispatcher = MagicMock()
    real_dispatcher.run = MagicMock(side_effect=lambda **kw: captured.update(kw) or _Result())

    monkeypatch.setattr(
        "polaris.entrypoints.scheduler.jobs.morning_alerts.AlertDispatcher",
        lambda session, **kw: real_dispatcher,
    )
    from polaris.entrypoints.scheduler.jobs.evening_alerts import run_evening_alerts

    run_evening_alerts()
    assert captured.get("header") == "evening"


def test_monthly_materialization_decorated_callable_directly(monkeypatch) -> None:
    _force_register_jobs()
    called = {}

    class _Service:
        def __init__(self, session):
            self.session = session

        def materialize_month(self, ref):
            called["ref"] = ref

    monkeypatch.setattr(
        "polaris.entrypoints.scheduler.jobs.monthly_materialization.ExpensesService",
        _Service,
    )

    from polaris.entrypoints.scheduler.jobs.monthly_materialization import (
        run_monthly_materialization,
    )

    run_monthly_materialization(today=date(2026, 5, 1))
    assert called == {"ref": "2026-05"}


def test_jobs_registered_via_scheduler_start(monkeypatch) -> None:
    monkeypatch.setenv("TIMEZONE", "UTC")
    get_settings.cache_clear()
    _force_register_jobs()
    from polaris.entrypoints.scheduler import shutdown, start

    start()
    try:
        ids = {job.id for job in runner._SCHEDULER.get_jobs()}
        # Expect at least 3 ids ending with our job names
        assert any(jid.endswith("run_morning_alerts") for jid in ids)
        assert any(jid.endswith("run_evening_alerts") for jid in ids)
        assert any(jid.endswith("run_monthly_materialization") for jid in ids)
    finally:
        shutdown()
