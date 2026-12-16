"""Grouped route queries rank bounded templates and retain sampled trends."""

import argparse
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from sentinel import app, cli
from sentinel.tools.observability import ObservabilityClient, ObservabilityConfig
from sentinel.tools.route_analysis import RouteAnalysisConfig

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
ROUTES = ("/checkout", "/orders/{id}", "/health")


def _config():
    return ObservabilityConfig.model_validate(
        {
            "service": "my-api",
            "prometheus_url": "https://metrics.example.test",
            "loki_url": "https://logs.example.test",
            "health_query": "health",
            "total_requests_query": "total",
            "failed_requests_query": "failed",
            "latency_p95_query": "latency",
            "logs_query": '{job="my-api"}',
            "window_minutes": 5,
            "minimum_request_count": 30,
            "impact_policy": {
                "scope": "service",
                "window_minutes": 5,
                "minimum_request_count": 30,
                "sev2_error_ratio": 0.05,
                "sev1_error_ratio": 0.2,
                "sev2_p95_seconds": 0.5,
                "sev1_p95_seconds": 2.0,
            },
            "route_analysis": {
                "route_label": "route",
                "allowed_routes": list(ROUTES),
                "total_requests_query": "route_total",
                "failed_requests_query": "route_failed",
                "latency_p95_query": "route_latency",
                "max_routes": 2,
                "trend_points": 5,
            },
        }
    )


def _transport(*, duplicate=False, missing_trend=False):
    calls = []
    values = {
        "route_total": [100, 80, 5],
        "route_failed": [12, 2, 0],
        "route_latency": [1.9, 0.4, 0.1],
    }

    def respond(request):
        calls.append((request.method, request.url.path))
        query = request.url.params["query"]
        if request.url.path == "/api/v1/query":
            if query in values:
                rows = [
                    {"metric": {"route": route}, "value": [NOW.timestamp(), str(value)]}
                    for route, value in zip(ROUTES, values[query])
                ]
                if duplicate:
                    rows.append(rows[0])
            else:
                scalar = {"health": 1, "total": 185, "failed": 14, "latency": 1.2}[
                    query
                ]
                rows = [{"metric": {}, "value": [NOW.timestamp(), str(scalar)]}]
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"resultType": "vector", "result": rows},
                },
            )
        if request.url.path == "/api/v1/query_range":
            rows = []
            for route, value in zip(ROUTES, values[query]):
                if (
                    missing_trend
                    and route == "/orders/{id}"
                    and query == "route_failed"
                ):
                    continue
                samples = []
                for index in range(5):
                    stamp = (NOW - timedelta(seconds=75 * (4 - index))).timestamp()
                    point = (
                        0.6
                        if query == "route_latency"
                        and route == "/orders/{id}"
                        and index == 2
                        else value
                    )
                    samples.append([stamp, str(point)])
                rows.append({"metric": {"route": route}, "values": samples})
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"resultType": "matrix", "result": rows},
                },
            )
        if request.url.path == "/loki/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"resultType": "streams", "result": []},
                },
            )
        raise AssertionError("Unexpected request")

    return httpx.MockTransport(respond), calls


def test_routes_are_ranked_and_trends_show_sampled_breaches():
    transport, calls = _transport()
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        snapshot = client.read("metrics", "diag-my-api", "my-api")
    findings = snapshot["route_findings"]
    assert [item["route"] for item in findings] == ["/checkout", "/orders/{id}"]
    assert findings[0]["error_ratio"] == 0.12
    assert findings[0]["trend_status"] == "breached_all_sampled_points"
    assert findings[1]["trend_status"] == "breached_some_sampled_points"
    assert len(findings[0]["trend_samples"]) == 5
    assert calls.count(("GET", "/api/v1/query_range")) == 3
    assert len(calls) == 9


def test_missing_route_trend_is_insufficient_not_sustained():
    transport, _ = _transport(missing_trend=True)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        findings = client.read("metrics", "diag-my-api", "my-api")["route_findings"]
    assert findings[1]["trend_status"] == "insufficient_data"


def test_duplicate_route_series_isolated_from_service_metrics():
    transport, _ = _transport(duplicate=True)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        snapshot = client.read("metrics", "diag-my-api", "my-api")
    assert snapshot["route_findings"] == []
    assert "invalid_response" in snapshot["quality_notes"][0]
    assert any(metric["id"] == "http_error_ratio" for metric in snapshot["metrics"])


def test_config_requires_unique_bounded_route_templates():
    with pytest.raises(ValueError):
        RouteAnalysisConfig(
            route_label="route",
            allowed_routes=["/orders/123", "/orders/123"],
            total_requests_query="a",
            failed_requests_query="b",
            latency_p95_query="c",
        )


def test_route_findings_reach_read_only_report(capsys):
    config = _config()
    transport, _ = _transport()
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        report = cli._read_only(
            argparse.Namespace(
                id="diag-my-api", service="my-api", summary="API requests are slow"
            ),
            client,
            impact_policy=config.impact_policy,
        )
    assert [item["route"] for item in report["route_findings"]] == [
        "/checkout",
        "/orders/{id}",
    ]
    assert report["diagnosis"]["status"] == "inconclusive"
    app._print_report(report, "text")
    output = capsys.readouterr().out
    assert "Route /checkout: 12/100 errors (12.0%)" in output
    assert "above Sev2 at every sampled point" in output
