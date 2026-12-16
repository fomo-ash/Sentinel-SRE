"""MCP errors pass through the existing graph diagnostic budget."""

from types import SimpleNamespace

import pytest

from sentinel.graph import build_graph
from sentinel.tools.diagnostic_mcp import MCPDiagnosticClient
from sentinel.tools.diagnostics import DiagnosticReadError


@pytest.mark.parametrize("payload", [None, {"error": []}, {"observation": {}}])
def test_bad_tool_result_stays_a_bounded_error(payload):
    client = MCPDiagnosticClient()
    client._call = lambda *_: SimpleNamespace(
        is_error=False, structured_content=payload
    )
    with pytest.raises(DiagnosticReadError, match="invalid_response"):
        client.read("health", "diag-db-auth", "api")


def test_stdio_exit_becomes_unavailable(monkeypatch):
    mcp = pytest.importorskip("mcp")
    stdio_parameters = mcp.StdioServerParameters
    monkeypatch.setattr(
        mcp,
        "StdioServerParameters",
        lambda **kwargs: stdio_parameters(
            command=kwargs["command"], args=["-c", "raise SystemExit(19)"]
        ),
    )
    with pytest.raises(DiagnosticReadError, match="unavailable"), MCPDiagnosticClient():
        pytest.fail("The exited MCP subprocess must not open a session")


def test_mcp_timeout_uses_graph_retry_budget():
    client = MCPDiagnosticClient()
    calls = []

    def timeout(tool, arguments):
        calls.append(tool)
        raise TimeoutError

    client._call = timeout
    result = build_graph(diagnostic_client=client).invoke(
        {
            "incident": {
                "id": "diag-db-auth",
                "service": "api",
                "summary": "Synthetic login failure",
            }
        },
        {
            "configurable": {
                "thread_id": "mcp-timeout",
                "investigation_mode": "simulated",
            }
        },
    )
    assert calls == [
        "incident_health",
        "incident_health",
        "incident_metrics",
        "incident_metrics",
        "incident_logs",
        "incident_logs",
    ]
    assert result["tool_call_count"] == len(calls)
    assert {item["category"] for item in result["diagnostic_failures"]} == {"timeout"}
