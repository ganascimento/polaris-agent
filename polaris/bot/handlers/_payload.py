"""Encode/decode helpers for `conversation_session.state_payload`.

The payload is a small JSON-serialisable dict that survives the time between
emitting an inline keyboard and receiving the user's button click. It carries
enough state for the callback handler to resume processing without re-parsing
the document.

Telegram limits `callback_data` to 64 bytes — we encode only an idempotency
token and a short choice index in `callback_data`, and look up the rest of
the context by token in the payload.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4


def new_token() -> str:
    """Short opaque idempotency token (12 chars from UUID4)."""
    return uuid4().hex[:12]


def make_callback_data(kind: str, token: str, choice: str | int) -> str:
    """Format callback_data string for inline buttons.

    Format: `<kind>:<token>:<choice>`. Total budget is 64 bytes; with the
    short token (12) + a small kind label (e.g., `confirm`) + a short choice
    we stay well under.
    """
    return f"{kind}:{token}:{choice}"


def parse_callback_data(data: str) -> tuple[str, str, str]:
    parts = data.split(":", 2)
    if len(parts) != 3:
        raise ValueError(f"malformed callback_data: {data!r}")
    return parts[0], parts[1], parts[2]


def encode_pending_state(
    *,
    kind: str,
    step: str,
    token: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the dict that goes into `conversation_session.state_payload`."""
    payload: dict[str, Any] = {"kind": kind, "step": step, "token": token}
    if extra:
        payload["extra"] = extra
    return payload


def decode_pending_state(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Return the payload dict (empty if None)."""
    return payload or {}
