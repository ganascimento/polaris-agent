"""Side-effect imports populate `_REGISTERED_JOBS` via @scheduled at import."""

from polaris.entrypoints.scheduler.jobs import (
    evening_alerts,  # noqa: F401
    invoice_closing,  # noqa: F401
    monthly_materialization,  # noqa: F401
    morning_alerts,  # noqa: F401
    session_cleanup,  # noqa: F401
)

__all__: list[str] = []
