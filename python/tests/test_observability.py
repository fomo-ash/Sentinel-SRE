"""Configured live reads feed validated graph evidence without writes."""

from datetime import UTC, datetime

import httpx
import pytest

from sentinel.graph import build_graph
from sentinel.tools.diagnostics import DiagnosticReadError
from sentinel.tools.observability import ObservabilityClient, ObservabilityConfig

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


def _config():
    return ObservabilityConfig(
        service="my-api",
        prometheus_url="https://metrics.example.test",
        loki_url="https://logs.example.test",
        health_query="up_query",
        total_requests_query="total_query",
        failed_requests_query="failed_query",
        latency_p95_query="latency_query",
        logs_query='{job="my-api"}',
        window_minutes=5,
    )


def _transport(
    *, stale=False, unauthorized=False, total=100, failed=12, latency_skew=0
):
    calls = []

    def respond(request):
        calls.append((request.method, request.url.path))
        if unauthorized:
            return httpx.Response(401)
        if request.url.path == "/api/v1/query":
            values = {
                "up_query": 1,
                "total_query": total,
                "failed_query": failed,
                "latency_query": 1.9,
            }
            query = request.url.params["query"]
            timestamp = NOW.timestamp() - (
                600 if stale else latency_skew if query == "latency_query" else 0
            )
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [
                            {"metric": {}, "value": [timestamp, str(values[query])]}
                        ],
                    },
                },
            )
        if request.url.path == "/loki/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "streams",
                        "result": [
                            {
                                "stream": {"component": "api", "level": "error"},
                                "values": [
                                    [
                                        str(int((NOW.timestamp() - 30) * 1e9)),
                                        "request timeout",
                                    ]
                                ],
                            }
                        ],
                    },
                },
            )
        raise AssertionError("Unexpected endpoint")

    return httpx.MockTransport(respond), calls


def test_observability_client_runs_read_only_graph_and_calculates_ratio():
    transport, calls = _transport()
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        graph = build_graph(diagnostic_client=client)
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "observability-test",
                    "investigation_mode": "simulated",
                }
            },
        )
    assert result["tool_call_count"] == 3
    assert result["diagnosis"]["status"] == "inconclusive"
    assert any(
        item["observation"].startswith(
            "http_error_ratio=0.12 ratio over 5m (calculated: 12 / 100)"
        )
        and "total_requests=100" in item["observation"]
        for item in result["evidence"]
    )
    assert {item["source_ref"].split(":", 1)[0] for item in result["evidence"]} == {
        "prometheus",
        "loki",
    }
    assert len(calls) == 5
    assert all(method == "GET" for method, _ in calls)


@pytest.mark.parametrize("problem", ["stale", "unauthorized"])
def test_observability_client_rejects_bad_metric_read(problem):
    transport, _ = _transport(
        stale=problem == "stale", unauthorized=problem == "unauthorized"
    )
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("health", "diag-my-api", "my-api")
    assert failure.value.category == ("stale" if problem == "stale" else "unavailable")


def test_observability_config_requires_https_for_remote_origin():
    with pytest.raises(ValueError):
        ObservabilityConfig.model_validate(
            {**_config().model_dump(), "prometheus_url": "http://example.com"}
        )


def test_zero_request_count_does_not_become_zero_error_ratio():
    transport, _ = _transport(total=0, failed=0)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        snapshot = client.read("metrics", "diag-my-api", "my-api")
    assert snapshot["metrics"] == []
    assert "below the configured minimum" in snapshot["quality_notes"][0]


def test_low_volume_quality_note_reaches_graph_report():
    transport, _ = _transport(total=5, failed=1)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        graph = build_graph(diagnostic_client=client)
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "low-volume-test",
                    "investigation_mode": "simulated",
                }
            },
        )
    assert not any(item["kind"] == "metric" for item in result["evidence"])
    assert "below the configured minimum" in result["quality_notes"][0]


def test_misaligned_metric_samples_are_rejected():
    transport, _ = _transport(latency_skew=45)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("metrics", "diag-my-api", "my-api")
    assert failure.value.category == "incompatible_window"


def test_metric_evidence_uses_source_sample_time():
    transport, _ = _transport(latency_skew=10)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        graph = build_graph(diagnostic_client=client)
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "sample-time-test",
                    "investigation_mode": "simulated",
                }
            },
        )
    latency = next(
        item
        for item in result["evidence"]
        if item["id"].endswith(":request_latency_p95_seconds")
    )
    assert latency["observed_at"] == "2026-12-16T09:59:50Z"


def test_failed_count_above_total_rejects_metric_read():
    transport, _ = _transport(total=10, failed=12)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("metrics", "diag-my-api", "my-api")
    assert failure.value.category == "invalid_response"


def test_configured_service_must_match_incident():
    transport, calls = _transport()
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("health", "diag-other", "other-service")
    assert failure.value.category == "invalid_response"
    assert calls == []
