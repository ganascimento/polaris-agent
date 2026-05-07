from __future__ import annotations

import io
import time
from zoneinfo import ZoneInfo

import pytest
from loguru import logger

from polaris.entrypoints.scheduler import (
    SchedulerAlreadyRunningError,
    registry,
    runner,
    scheduled,
    shutdown,
    start,
)
from polaris.infra.config import get_settings


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    get_settings.cache_clear()
    registry._reset_for_tests()
    runner._reset_for_tests()
    yield
    runner._reset_for_tests()
    registry._reset_for_tests()
    get_settings.cache_clear()


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


def _wait_for(predicate, timeout: float = 3.0, step: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


def test_start_runs_registered_job_at_next_run_time():
    counter = [0]

    @scheduled("0 8 * * *")
    def increment() -> None:
        counter[0] += 1

    start()
    try:
        runner.add_immediate_job_for_tests(increment, delay_seconds=0.3)
        assert _wait_for(lambda: counter[0] >= 1, timeout=5.0)
        assert counter[0] == 1
    finally:
        shutdown()


def test_start_twice_raises_already_running():
    start()
    try:
        with pytest.raises(SchedulerAlreadyRunningError):
            start()
    finally:
        shutdown()


def test_shutdown_without_start_is_noop():
    shutdown()
    shutdown()


def test_start_logs_count_and_tz(monkeypatch, log_sink):
    monkeypatch.setenv("TIMEZONE", "UTC")
    get_settings.cache_clear()
    try:
        start()
        try:
            output = log_sink.getvalue()
            assert "scheduler started" in output
            assert "tz=UTC" in output
        finally:
            shutdown()
    finally:
        get_settings.cache_clear()


def test_invalid_cron_logs_and_continues(log_sink):
    @scheduled("0 8 * * *")
    def good() -> None:
        return None

    @scheduled("abc")
    def bad() -> None:
        return None

    start()
    try:
        jobs = runner._SCHEDULER.get_jobs()
        job_ids = {job.id for job in jobs}
        good_id = f"{good.__module__}.{good.__name__}"
        bad_id = f"{bad.__module__}.{bad.__name__}"
        assert good_id in job_ids
        assert bad_id not in job_ids
        output = log_sink.getvalue()
        assert "ERROR" in output
        assert bad_id in output
    finally:
        shutdown()


def test_runner_uses_settings_timezone(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "UTC")
    get_settings.cache_clear()
    try:
        start()
        try:
            assert runner._SCHEDULER.timezone == ZoneInfo("UTC")
        finally:
            shutdown()
    finally:
        get_settings.cache_clear()
