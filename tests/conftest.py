import pytest

from tests._helpers.network_guard import install_outbound_llm_guard


@pytest.fixture(autouse=True)
def _block_outbound_llm():
    """Auto-active per test — fails any unmocked HTTP call to LLM provider hosts.

    Tests that legitimately need to register their own LLM mocks (e.g.
    `tests/integration/llm/test_factory.py`) can still open their own
    `respx.mock(...)` context inside the test; respx supports nested routers.
    """
    router = install_outbound_llm_guard()
    router.start()
    try:
        yield
    finally:
        router.stop()
