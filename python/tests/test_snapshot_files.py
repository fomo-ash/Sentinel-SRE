"""An exported project snapshot can enter the read-only graph safely."""

import json

import pytest

from sentinel import app
from sentinel.tools.diagnostics import DiagnosticReadError
from sentinel.tools.snapshot_files import SnapshotDirectoryClient


def _write(directory, name, payload):
    (directory / name).write_text(json.dumps(payload), encoding="utf-8")


def test_analyze_exported_project_snapshots(tmp_path, capsys):
    common = {
        "incident_id": "diag-my-api",
        "service": "my-api",
        "observed_at": "2026-12-16T10:00:00Z",
    }
    _write(
        tmp_path,
        "health.json",
        {
            **common,
            "status": "degraded",
            "checks": [
                {
                    "id": "readiness",
                    "status": "degraded",
                    "detail": "Readiness probe slow.",
                }
            ],
        },
    )
    _write(
        tmp_path,
        "metrics.json",
        {
            **common,
            "metrics": [
                {
                    "id": "errors",
                    "name": "http_error_ratio",
                    "value": 0.12,
                    "unit": "ratio",
                    "window": "5m",
                }
            ],
        },
    )
    _write(tmp_path, "logs.json", {**common, "entries": []})
    assert (
        app.main(
            [
                "analyze",
                "--snapshot-dir",
                str(tmp_path),
                "--id",
                "diag-my-api",
                "--service",
                "my-api",
                "--summary",
                "API requests are slow",
                "--format",
                "json",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["tool_call_count"] == 3
    assert report["final_severity"] == "unknown"
    assert report["diagnosis"]["status"] == "inconclusive"
    assert {item["source_ref"] for item in report["evidence"]} == {
        "file:health.json#checks/readiness",
        "file:metrics.json#metrics/errors",
    }


def test_snapshot_adapter_rejects_mismatched_identity(tmp_path):
    _write(
        tmp_path,
        "health.json",
        {
            "incident_id": "diag-other",
            "service": "api",
            "observed_at": "2026-12-16T10:00:00Z",
            "status": "unknown",
            "checks": [],
        },
    )
    client = SnapshotDirectoryClient(tmp_path)
    with pytest.raises(DiagnosticReadError) as failure:
        client.read("health", "diag-expected", "api")
    assert failure.value.category == "invalid_response"


def test_snapshot_adapter_rejects_symlink_and_large_file(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "health.json"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this account")
    client = SnapshotDirectoryClient(tmp_path)
    with pytest.raises(DiagnosticReadError) as failure:
        client.read("health", "diag-expected", "api")
    assert failure.value.category == "invalid_response"
    link.unlink()
    link.write_bytes(b"x" * 256_001)
    with pytest.raises(DiagnosticReadError) as failure:
        client.read("health", "diag-expected", "api")
    assert failure.value.category == "invalid_response"
