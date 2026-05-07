from __future__ import annotations

import pytest

from polaris.entrypoints.scheduler import registry
from polaris.entrypoints.scheduler.registry import scheduled


@pytest.fixture(autouse=True)
def _reset_registry():
    registry._reset_for_tests()
    yield
    registry._reset_for_tests()


def test_scheduled_decorator_registers_function():
    @scheduled("0 8 * * *")
    def f() -> int:
        return 1

    assert len(registry._REGISTERED_JOBS) == 1
    cron_expr, func = registry._REGISTERED_JOBS[0]
    assert cron_expr == "0 8 * * *"
    # The wrapped callable should still execute the body.
    assert func() == 1


def test_scheduled_decorator_preserves_function_signature_and_returns():
    @scheduled("*/5 * * * *")
    def f(arg: int = 0) -> int:
        """original docstring."""
        return arg + 1

    assert f.__name__ == "f"
    assert f.__doc__ == "original docstring."
    assert f(arg=1) == 2
    assert f(41) == 42


def test_scheduled_decorator_idempotent_on_same_function():
    @scheduled("0 8 * * *")
    @scheduled("0 8 * * *")
    def f() -> None:
        return None

    job_ids = [f"{fn.__module__}.{fn.__name__}" for _, fn in registry._REGISTERED_JOBS]
    matching = [jid for jid in job_ids if jid.endswith(".f")]
    assert len(matching) == 1


def test_reset_for_tests_clears_registry():
    @scheduled("0 8 * * *")
    def a() -> None:
        return None

    @scheduled("0 9 * * *")
    def b() -> None:
        return None

    assert len(registry._REGISTERED_JOBS) == 2
    registry._reset_for_tests()
    assert registry._REGISTERED_JOBS == []


def test_decorator_does_not_validate_cron_at_import_time():
    @scheduled("not a cron")
    def f() -> None:
        return None

    assert len(registry._REGISTERED_JOBS) == 1
    assert registry._REGISTERED_JOBS[0][0] == "not a cron"
