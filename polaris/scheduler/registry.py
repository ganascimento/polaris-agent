from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

_REGISTERED_JOBS: list[tuple[str, Callable[..., Any]]] = []
_SEEN: set[str] = set()


def scheduled(cron: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        target = func
        while hasattr(target, "__wrapped__"):
            target = target.__wrapped__
        job_id = f"{target.__module__}.{target.__name__}"
        if job_id not in _SEEN:
            _SEEN.add(job_id)
            _REGISTERED_JOBS.append((cron, target))

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return func(*args, **kwargs)

        return wrapper

    return decorator


def _reset_for_tests() -> None:
    _REGISTERED_JOBS.clear()
    _SEEN.clear()
