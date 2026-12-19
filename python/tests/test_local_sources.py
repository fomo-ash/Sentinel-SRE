"""Local HTTP and file sources stay bounded and read-only through the graph."""

import argparse
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from sentinel import app, cli
from sentinel.graph import build_graph
from sentinel.tools.diagnostics import DiagnosticReadError
from sentinel.tools.local_sources import LocalSourceClient, LocalSourceConfig

NOW = datetime(2026, 12, 19, tzinfo=UTC)
HEALTH = "http://127.0.0.1:18000/health"
METRICS = "http://127.0.0.1:18000/stats"


def _config(**extra):
    return LocalSourceConfig.model_validate(
        {"service": "tcs-api", "health_url": HEALTH, **extra}
    )


def _transport(*, health=None, metrics=None, status=200):
    def respond(request):
        if request.url.path == "/health":
            return httpx.Response(status, json=health or {"status": "ok"})
        if request.url.path == "/stats":
            return httpx.Response(200, json=metrics or {})
        return httpx.Response(404)

    return httpx.MockTransport(respond)


def test_local_health_only_graph_and_optional_model(tmp_path):
    config = _config()

    class Model:
        def invoke(self, payload):
            data = json.loads(payload)
            assert data["incident"]["service"] == "tcs-api"
            assert len(data["current_evidence"]) == 1
            return {
                "hypotheses": [
                    {
                        "cause": "The forecast model may be missing.",
                        "supporting_evidence_ids": ["diag-tcs:health:availability"],
                        "next_check": {
                            "component": "forecast-model",
                            "kind": "health",
                            "distinguishes": "Whether a model artifact is loaded.",
                        },
                    }
                ]
            }

    with LocalSourceClient(
        config,
        tmp_path,
        transport=_transport(health={"status": "no_model"}),
        now=NOW,
    ) as client:
        report = cli._read_only(
            argparse.Namespace(
                id="diag-tcs", service="tcs-api", summary="Plan route unavailable"
            ),
            client,
            live_hypothesis_model=Model(),
        )
    assert report["diagnostic_failures"] == []
    assert report["evidence"][0]["source_ref"] == "local:health/availability"
    assert report["evidence"][0]["observation"].startswith("unhealthy:")
    assert report["hypothesis_assessments"][0]["source"] == "model"
    assert report["hypothesis_model_failure"] is None
    assert report["diagnosis"]["status"] == "inconclusive"
    assert report["final_severity"] == "unknown"
    assert any("No local metrics" in note for note in report["quality_notes"])


def test_local_metrics_and_recent_jsonl_logs(tmp_path):
    log_path = tmp_path / "app.jsonl"
    log_path.write_text(
        "\n".join(
            json.dumps(item)
            for item in [
                {
                    "timestamp": (NOW - timedelta(minutes=10)).isoformat(),
                    "level": "info",
                    "message": "old event",
                },
                {
                    "timestamp": (NOW - timedelta(seconds=10)).isoformat(),
                    "level": "warning",
                    "message": "model not loaded",
                },
            ]
        )
    )
    config = _config(
        metrics_url=METRICS,
        metrics=[
            {
                "id": "requests",
                "field": "api.requests",
                "unit": "count",
                "window": "5m",
            },
            {"id": "errors", "field": "api.errors", "unit": "count", "window": "5m"},
        ],
        logs_file="app.jsonl",
    )
    with LocalSourceClient(
        config,
        tmp_path,
        transport=_transport(metrics={"api": {"requests": 12}}),
        now=NOW,
    ) as client:
        metrics = client.read("metrics", "diag-tcs", "tcs-api")
        logs = client.read("logs", "diag-tcs", "tcs-api", limit=20)
    assert [item["value"] for item in metrics["metrics"]] == [12.0]
    assert any("errors is missing" in note for note in metrics["quality_notes"])
    assert any("freshness is unverified" in note for note in metrics["quality_notes"])
    assert len(logs["entries"]) == 1
    assert logs["entries"][0]["level"] == "warn"
    with LocalSourceClient(
        config,
        tmp_path,
        transport=_transport(metrics={"api": {"requests": 12}}),
        now=NOW,
    ) as client:
        report = cli._read_only(
            argparse.Namespace(id="diag-tcs", service="tcs-api", summary="Check API"),
            client,
        )
    metric = next(item for item in report["evidence"] if item["kind"] == "metric")
    log = next(item for item in report["evidence"] if item["kind"] == "log")
    assert metric["measurement"]["value"] == 12.0
    assert log["log_detail"]["message"] == "model not loaded"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/health",
        "http://example.com/health",
        "http://user:pass@127.0.0.1/health",
        "http://127.0.0.1/health?token=secret",
        "http://127.0.0.1/health#fragment",
        "http://127.0.0.1:99999/health",
    ],
)
def test_local_config_rejects_nonlocal_or_credentialed_urls(url):
    with pytest.raises(ValueError):
        _config(health_url=url)


def test_local_metrics_url_requires_explicit_fields():
    with pytest.raises(ValueError, match="field mappings"):
        _config(metrics_url=METRICS)


def test_local_health_failure_paths_and_identity(tmp_path):
    with LocalSourceClient(
        _config(), tmp_path, transport=_transport(status=503), now=NOW
    ) as client:
        assert client.read("health", "diag-tcs", "tcs-api")["status"] == "unhealthy"
        with pytest.raises(DiagnosticReadError) as error:
            client.read("health", "diag-tcs", "other-service")
        assert error.value.category == "invalid_response"

    transport = httpx.MockTransport(
        lambda _: httpx.Response(302, headers={"location": "/ok"})
    )
    with LocalSourceClient(_config(), tmp_path, transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as error:
            client.read("health", "diag-tcs", "tcs-api")
        assert error.value.category == "invalid_response"

    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"x" * 64_001)
    )
    with LocalSourceClient(_config(), tmp_path, transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as error:
            client.read("health", "diag-tcs", "tcs-api")
        assert error.value.category == "invalid_response"


def test_local_log_file_invalid_and_model_route_requires_injection(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(
        '{"timestamp":"2026-12-19T00:00:01Z","level":"info","message":"future"}'
    )
    with LocalSourceClient(_config(logs_file="bad.jsonl"), tmp_path, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as error:
            client.read("logs", "diag-tcs", "tcs-api")
        assert error.value.category == "invalid_response"

    graph = build_graph(diagnostic_client=object())
    with pytest.raises(ValueError, match="injected model"):
        graph.invoke(
            {"incident": {"id": "diag-tcs", "service": "tcs-api", "summary": "Down"}},
            {
                "configurable": {
                    "thread_id": "local-missing-model",
                    "investigation_mode": "simulated",
                    "live_model_mode": "hypotheses",
                }
            },
        )


def test_model_provider_error_does_not_change_formal_diagnosis(tmp_path):
    class FailingModel:
        def invoke(self, payload):
            raise RuntimeError("provider unavailable")

    with LocalSourceClient(
        _config(),
        tmp_path,
        transport=_transport(health={"status": "no_model"}),
        now=NOW,
    ) as client:
        report = cli._read_only(
            argparse.Namespace(
                id="diag-tcs-failure", service="tcs-api", summary="Plan unavailable"
            ),
            client,
            live_hypothesis_model=FailingModel(),
        )
    assert report["hypothesis_model_failure"] == "provider_error"
    assert report["hypothesis_assessments"] == []
    assert report["diagnosis"]["status"] == "inconclusive"
    assert report["final_severity"] == "unknown"


def test_broken_optional_metrics_preserve_health_evidence(tmp_path):
    def respond(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(503, json={"error": "down"})

    config = _config(
        metrics_url=METRICS,
        metrics=[
            {"id": "requests", "field": "requests", "unit": "count", "window": "5m"}
        ],
    )
    with LocalSourceClient(
        config, tmp_path, transport=httpx.MockTransport(respond), now=NOW
    ) as client:
        report = cli._read_only(
            argparse.Namespace(
                id="diag-tcs-metrics", service="tcs-api", summary="Check API"
            ),
            client,
        )
    assert any(item["kind"] == "health" for item in report["evidence"])
    assert any(
        item["kind"] == "metrics" and item["category"] == "unavailable"
        for item in report["diagnostic_failures"]
    )


def test_inspect_cli_wires_local_config_without_model(tmp_path, monkeypatch, capsys):
    config_path = tmp_path / "local.json"
    config_path.write_text(json.dumps({"service": "tcs-api", "health_url": HEALTH}))
    real_client = LocalSourceClient

    def client_factory(config, config_dir):
        return real_client(
            config,
            config_dir,
            transport=_transport(health={"status": "ok"}),
            now=NOW,
        )

    monkeypatch.setattr(app, "LocalSourceClient", client_factory)
    assert (
        app.main(
            [
                "inspect",
                "--config",
                str(config_path),
                "--id",
                "diag-tcs",
                "--service",
                "tcs-api",
                "--summary",
                "Check planning API",
                "--format",
                "json",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["diagnostic_failures"] == []
    assert report["evidence"][0]["source_ref"] == "local:health/availability"
