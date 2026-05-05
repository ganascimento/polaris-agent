from __future__ import annotations

from typing import Any


class SnapshotBuilderError(Exception): ...


class SnapshotDeserializationError(Exception): ...


class Round1ConfigError(Exception): ...


class TimeBudgetExceededError(Exception):
    def __init__(
        self, *, elapsed_s: float, deadline_s: float, last_node: str | None = None
    ) -> None:
        self.elapsed_s = elapsed_s
        self.deadline_s = deadline_s
        self.last_node = last_node
        super().__init__(
            f"debate exceeded deadline {deadline_s:.1f}s "
            f"(elapsed={elapsed_s:.1f}s, last_node={last_node})"
        )


class AgentMessageInvalidError(Exception):
    def __init__(self, errors: list[dict[str, Any]]) -> None:
        self.errors = errors
        first = errors[0] if errors else {"msg": "validation failed"}
        loc = ".".join(str(p) for p in first.get("loc", ()))
        msg = first.get("msg", "validation failed")
        suffix = f"{loc}: {msg}" if loc else msg
        super().__init__(f"agent message invalid: {suffix}")
