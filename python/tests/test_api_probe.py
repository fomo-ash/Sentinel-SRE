"""A direct request gives bounded symptoms without claiming a cause."""

import httpx
import pytest

from sentinel.tools.api_probe import probe_api


def test_probe_reads_status_without_response_body_or_redirect():
    calls = []

    def respond(request):
        calls.append((request.method, str(request.url)))
        return httpx.Response(503, content=b"private body")

    result = probe_api(
        "https://example.com/api/orders?token=private",
        transport=httpx.MockTransport(respond),
    )
    assert result["status"] == 503
    assert result["elapsed_ms"] >= 0
    assert result["url"] == "https://example.com/api/orders"
    assert calls == [("GET", "https://example.com/api/orders?token=private")]
    assert "body" not in result


@pytest.mark.parametrize(
    "url",
    ["http://example.com/api", "https://user:pass@example.com/api", "file:///tmp/x"],
)
def test_probe_rejects_unsafe_urls(url):
    with pytest.raises(ValueError):
        probe_api(url)


def test_probe_keeps_redirect_as_observation():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(302, headers={"location": "https://other.test/"})
    )
    assert probe_api("https://example.com/api", transport=transport)["status"] == 302
