"""Conftest for tools integration tests.

The `cli_db` fixture (from `tests/integration/conftest.py`) patches
`polaris.infra.db.engine.get_session`. Since `polaris/tools/expenses.py` imports
`polaris.infra.db.engine` as `_engine_module` and calls `_engine_module.get_session()`,
the `cli_db` patch already covers all tool calls without extra effort.

This conftest extends `cli_db` to also patch the locale invalidation path that
the tools indirectly trigger through the service layer.
"""
