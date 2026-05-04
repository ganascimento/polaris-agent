from __future__ import annotations

from typing import Any


class SnapshotBuilderError(Exception): ...


class SnapshotDeserializationError(Exception): ...


class Round1ConfigError(Exception): ...


class AgentMessageInvalidError(Exception):
    def __init__(self, errors: list[dict[str, Any]]) -> None:
        self.errors = errors
        first = errors[0] if errors else {"msg": "validation failed"}
        loc = ".".join(str(p) for p in first.get("loc", ()))
        msg = first.get("msg", "validation failed")
        suffix = f"{loc}: {msg}" if loc else msg
        super().__init__(f"agent message invalid: {suffix}")
