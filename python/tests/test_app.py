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
