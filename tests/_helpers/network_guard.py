"""Outbound LLM call guard for tests.

Installs respx routes covering LLM provider hosts; any HTTP call to those hosts
that isn't explicitly mocked by the test raises an `AssertionError` mentioning
the host. This codifies PRD §7.6.4 ("CI fails if any test attempts a real
outbound LLM call") in code rather than relying on test discipline.
"""

from __future__ import annotations

import respx

_BLOCKED_HOSTS = (
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
)


def install_outbound_llm_guard() -> respx.MockRouter:
    """Return a respx MockRouter blocking outbound LLM provider calls.

    The router is permissive for non-LLM hosts (`assert_all_mocked=False`); any
    request matching one of `_BLOCKED_HOSTS` raises `AssertionError` with the
    host name in the message.
    """

    router = respx.mock(assert_all_called=False, assert_all_mocked=False)
    for host in _BLOCKED_HOSTS:
        router.route(host=host).mock(side_effect=AssertionError(f"unmocked HTTP call to {host}"))
    return router
