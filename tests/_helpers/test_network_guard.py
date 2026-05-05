import httpx
import pytest


def _do_outbound_call(host: str) -> None:
    httpx.post(f"{host}/v1/chat/completions", json={"x": 1}, timeout=1)


@pytest.mark.parametrize(
    "host",
    [
        "https://api.openai.com",
        "https://api.anthropic.com",
        "https://generativelanguage.googleapis.com",
    ],
)
def test_outbound_llm_call_is_blocked(host):
    with pytest.raises(BaseException) as excinfo:
        _do_outbound_call(host)
    msg = str(excinfo.value)
    assert "unmocked" in msg.lower() or host.replace("https://", "") in msg
