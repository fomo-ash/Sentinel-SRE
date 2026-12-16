"""The public demo owns its subprocess and works without a running service."""

import json
from types import SimpleNamespace

import pytest

from sentinel import app

pytest_plugins = ["test_recovery_integration"]


def test_demo_runs_an_isolated_read_only_investigation(
    mock_binary, monkeypatch, capsys
):
    monkeypatch.setenv("SENTINEL_MOCK_SERVICE_URL", "http://127.0.0.1:1")
    assert (
        app.main(["demo", "--mock-binary", str(mock_binary), "--format", "json"]) == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["tool_call_count"] == 3
    assert result["diagnosis"]["status"] == "supported"
    assert app.os.environ["SENTINEL_MOCK_SERVICE_URL"] == "http://127.0.0.1:1"


def test_demo_refuses_noninteractive_remediation(mock_binary, monkeypatch, capsys):
    monkeypatch.setattr(app.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(SystemExit, match="2"):
        app.main(["demo", "--mock-binary", str(mock_binary), "--remediate"])
    assert "interactive terminal" in capsys.readouterr().err


@pytest.mark.parametrize("scenario", ["diag-degraded", "diag-db-auth", "diag-missing"])
def test_text_demo_explains_evidence_and_policy(mock_binary, capsys, scenario):
    assert (
        app.main(
            [
                "demo",
                "--mock-binary",
                str(mock_binary),
                "--scenario",
                scenario,
                "--summary",
                "API requests are slow",
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "Severity explanation" in output
    assert "Diagnosis method deterministic" in output
    if scenario == "diag-degraded":
        assert "http_error_ratio=0.12 ratio over 5m" in output
        assert "request_latency_p95_seconds=1.9 seconds over 5m" in output
        assert "GET /incidents/diag-degraded/logs#entries/api-request-timeout" in output
        assert "did not meet the supported database-login rejection rule" in output
    elif scenario == "diag-db-auth":
        assert "Supporting evidence diag-db-auth:health:database_auth" in output
        assert "diag-db-auth:log:db-auth-rejected" in output
        assert "Diagnosis explanation" not in output
    else:
        assert "No current observations were available for diagnosis." in output
